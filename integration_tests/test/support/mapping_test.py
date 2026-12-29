"""Shared mapping checks for the real orchestration WebSocket API."""

from time import monotonic
import unittest

from explore_lite_msgs.action import Explore
import rclpy
from rclpy.action import ActionClient

from support.websocket_ui_client import WebSocketUiClient


class MappingTestCase(unittest.TestCase):
    startup_timeout_seconds = 60.0
    command_timeout_seconds = 15.0
    mapping_completion_timeout_seconds = 600.0

    @classmethod
    def setUpClass(cls):
        rclpy.init()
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

    def _start_and_complete_mapping(self):
        self._wait_for_mapping_prerequisites()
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
