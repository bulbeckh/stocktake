"""Shared mapping, route construction and stocktake checks over the orchestration WebSocket API."""

import json
import os
from pathlib import Path
from threading import Condition, Thread
from time import monotonic
import unittest

from explore_lite_msgs.action import Explore
from gazebo_rfid_plugin.msg import WaypointRFIDScan
import rclpy
from rclpy.action import ActionClient
from rclpy.executors import SingleThreadedExecutor
from stocktake_nvidia_swagger_msgs.srv import GenerateWaypointGraph

from support.websocket_ui_client import WebSocketUiClient


class MappingTestCase(unittest.TestCase):
    startup_timeout_seconds = 60.0
    command_timeout_seconds = 15.0
    mapping_completion_timeout_seconds = 600.0
    route_construction_timeout_seconds = 180.0
    stocktake_completion_timeout_seconds = 900.0

    @classmethod
    def setUpClass(cls):
        rclpy.init()
        cls.artifacts = Path(os.environ["STOCKTAKE_ARTIFACT_DIR"])
        cls.probe = rclpy.create_node(f"{cls.__name__}_probe", parameter_overrides=[
            rclpy.parameter.Parameter("use_sim_time", value=True)
        ])

    @classmethod
    def tearDownClass(cls):
        cls.probe.destroy_node()
        rclpy.shutdown()

    def _wait_until(self, description, predicate):
        deadline = monotonic() + self.startup_timeout_seconds
        while monotonic() < deadline:
            rclpy.spin_once(self.probe, timeout_sec=0.1)
            if predicate():
                return
        self.fail(f"timed out after {self.startup_timeout_seconds:.0f}s waiting for {description}")

    def _wait_for_mapping_prerequisites(self):
        self._wait_until("the orchestration node", lambda: "/orchestration_node" in {
            f"{namespace}/{name}".replace("//", "/")
            for name, namespace in self.probe.get_node_names_and_namespaces()
        })
        explore_client = ActionClient(self.probe, Explore, "/explore")
        try:
            self._wait_until("the /explore action server", explore_client.server_is_ready)
        finally:
            explore_client.destroy()

        waypoint_graph_client = self.probe.create_client(
            GenerateWaypointGraph, "/generate_waypoint_graph"
        )
        try:
            self._wait_until(
                "the /generate_waypoint_graph service", waypoint_graph_client.service_is_ready
            )
        finally:
            self.probe.destroy_client(waypoint_graph_client)

    def _start_and_complete_mapping(self):
        self._wait_for_mapping_prerequisites()
        inventory = json.loads((self.artifacts / "rfid_ground_truth.json").read_text())
        self.expected_uids = {tag["uid"] for tag in inventory}
        self.assertTrue(self.expected_uids)
        self.assertTrue(all(self.expected_uids), "empty RFID UID in generated world")
        self.assertEqual(len(inventory), len(self.expected_uids), "duplicate RFID UIDs")
        ui = WebSocketUiClient(self.websocket_url, self.command_timeout_seconds)
        self.addCleanup(ui.close)
        health = ui.get_health()
        self.assertEqual("IDLE", health["state"])
        self.assertFalse(health["paused"])
        initial_state = ui.connect()
        self.assertEqual("IDLE", initial_state["state"])
        self.assertFalse(initial_state["paused"])

        acknowledgement = ui.command_ack("start_mapping")
        self.assertEqual("accepted", acknowledgement["status"], acknowledgement.get("reason"))
        mapping_state = ui.wait_for_state("MAPPING", paused=False)
        self.assertEqual("MAPPING", mapping_state["state"])
        completion_state = ui.wait_for_mapping_completion(
            self.mapping_completion_timeout_seconds
        )
        self.assertEqual("CONSTRUCTING_ROUTE", completion_state["state"])
        return ui

    def _wait_for_route_construction(self, ui):
        route_completion_state = ui.wait_for_state(
            "IDLE", paused=False, timeout_seconds=self.route_construction_timeout_seconds
        )
        self.assertEqual("IDLE", route_completion_state["state"])
        map_id = route_completion_state["map_id"]
        self.assertTrue(map_id, "route construction returned to IDLE without an active map")
        maps = ui.list_maps()
        active_map = next((item for item in maps["maps"] if item["id"] == map_id), None)
        self.assertIsNotNone(active_map, f"completed map {map_id!r} was not listed")
        self.assertTrue(active_map["has_map"], f"map {map_id!r} is missing its saved map")
        self.assertTrue(active_map["has_graph"], f"map {map_id!r} is missing its waypoint graph")

        directory = self.artifacts / "maps" / map_id
        for filename in ("map.png", "map.yaml", "swagger_generated_graph.png", "manifest.json"):
            self.assertGreater((directory / filename).stat().st_size, 0, filename)
        graph = json.loads((directory / "waypoint_graph.json").read_text())
        self.waypoint_ids = {node["id"] for node in graph["nodes"]}

    def _capture_scans(self):
        self.scans = []
        self.scan_received = Condition()
        output = (self.artifacts / "rfid_scans.jsonl").open("w", buffering=1)
        self.addCleanup(output.close)

        def receive(message):
            response = message.response
            record = {
                "waypoint_node_id": message.waypoint_node_id,
                "time": {"sec": response.time.sec, "nanosec": response.time.nanosec},
                "tags": [{"uid": tag.uid, "data": tag.data, "rssi": tag.rssi}
                         for tag in response.scan],
            }
            output.write(json.dumps(record) + "\n")
            with self.scan_received:
                self.scans.append(record)
                self.scan_received.notify_all()

        subscription = self.probe.create_subscription(
            WaypointRFIDScan, "/stocktake/rfid_scans", receive, 10
        )
        self.addCleanup(self.probe.destroy_subscription, subscription)
        # The WebSocket client blocks while the robot navigates.
        executor = SingleThreadedExecutor()
        executor.add_node(self.probe)
        thread = Thread(target=executor.spin)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(executor.shutdown)
        self._wait_for_scan_publisher(subscription)

    def _wait_for_scan_publisher(self, subscription):
        deadline = monotonic() + self.command_timeout_seconds
        while monotonic() < deadline:
            if subscription.get_publisher_count():
                return
            with self.scan_received:
                self.scan_received.wait(timeout=0.1)
        self.fail("no publisher on /stocktake/rfid_scans")

    def _verify_scans(self, details):
        # ROS delivery can lag behind the terminal WebSocket message.
        with self.scan_received:
            self.scan_received.wait_for(
                lambda: len(self.scans) >= details["scan_count"], self.command_timeout_seconds
            )
            scans = list(self.scans)
        observations = [tag["uid"] for scan in scans for tag in scan["tags"]]
        observed = set(observations)
        missed = self.expected_uids - observed
        coverage = 100 * len(self.expected_uids & observed) / len(self.expected_uids)
        diagnostic = f"RFID coverage {coverage:.1f}%, missed UIDs: {sorted(missed)}"
        print(f"RFID coverage {coverage:.1f}% ({len(self.expected_uids & observed)}/"
              f"{len(self.expected_uids)}), {len(scans)} scans, {len(observations)} observations")
        self.assertEqual(details["scan_count"], len(scans), diagnostic)
        self.assertEqual(details["tag_count"], len(observations), diagnostic)
        self.assertEqual(details["waypoint_count"], len(self.waypoint_ids), diagnostic)
        self.assertFalse(observed - self.expected_uids,
                         f"unexpected UIDs: {sorted(observed - self.expected_uids)}. {diagnostic}")
        for scan in scans:
            self.assertIn(scan["waypoint_node_id"], self.waypoint_ids, diagnostic)
            self.assertLess(scan["time"]["nanosec"], 1_000_000_000, diagnostic)
        self.assertGreater(len(scans), 0, diagnostic)
        self.assertGreater(len(observations), 0, diagnostic)

    def _run_and_verify_stocktake(self, ui):
        self._capture_scans()
        acknowledgement = ui.command_ack("start_stocktake")
        self.assertEqual("accepted", acknowledgement["status"], acknowledgement.get("reason"))
        stocktake_state = ui.wait_for_state("NAVIGATING", paused=False)
        self.assertEqual("NAVIGATING", stocktake_state["state"])
        result = ui.wait_for_action_result(
            "stocktake", timeout_seconds=self.stocktake_completion_timeout_seconds
        )
        self.assertEqual("succeeded", result["status"], result.get("reason"))
        details = result["details"]
        self.assertGreater(details["waypoint_count"], 0)
        self.assertEqual(details["waypoint_count"], details["waypoints_visited"])
        self._verify_scans(details)
        completion_state = ui.wait_for_state("IDLE", paused=False)
        self.assertEqual("IDLE", completion_state["state"])
