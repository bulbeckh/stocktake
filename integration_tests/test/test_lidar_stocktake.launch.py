"""End-to-end LIDAR mapping, route construction, and stocktake launch test."""

from pathlib import Path

from launch import LaunchDescription
from launch.actions import IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
import launch_testing
from lifecycle_msgs.msg import State
from lifecycle_msgs.srv import GetState
import rclpy

from stocktake_nvidia_swagger_msgs.srv import GenerateWaypointGraph

from support.mapping_test import MappingTestCase


def generate_test_description():
    system_launch = Path(__file__).with_name("lidar_mapping_system.launch.py")
    return LaunchDescription([
        IncludeLaunchDescription(PythonLaunchDescriptionSource(str(system_launch))),
        launch_testing.actions.ReadyToTest(),
    ])


class TestLidarStocktake(MappingTestCase):
    route_construction_timeout_seconds = 180.0
    stocktake_completion_timeout_seconds = 900.0
    websocket_url = "ws://127.0.0.1:19002/ws"

    def _lifecycle_state(self, node_name):
        client = self.probe.create_client(GetState, f"{node_name}/get_state")
        try:
            if not client.wait_for_service(timeout_sec=0.1):
                return None
            future = client.call_async(GetState.Request())
            rclpy.spin_until_future_complete(self.probe, future, timeout_sec=0.5)
            return future.result().current_state.id if future.done() and future.result() else None
        finally:
            self.probe.destroy_client(client)

    def _wait_for_mapping_prerequisites(self):
        super()._wait_for_mapping_prerequisites()
        waypoint_graph_client = self.probe.create_client(
            GenerateWaypointGraph, "/generate_waypoint_graph"
        )
        try:
            self._wait_until(
                "the /generate_waypoint_graph service", waypoint_graph_client.service_is_ready
            )
        finally:
            self.probe.destroy_client(waypoint_graph_client)
        self._wait_until("slam_toolbox to become active", lambda: self._lifecycle_state("/slam_toolbox") == State.PRIMARY_STATE_ACTIVE)
        self._wait_until("amcl to become inactive for mapping", lambda: self._lifecycle_state("/amcl") == State.PRIMARY_STATE_INACTIVE)

    def test_mapping_route_construction_and_stocktake(self):
        ui = self._start_and_complete_mapping()
        route_completion_state = ui.wait_for_state(
            "IDLE", paused=False, timeout_seconds=self.route_construction_timeout_seconds
        )
        self.assertEqual("IDLE", route_completion_state["state"])
        map_id = route_completion_state["map_id"]
        self.assertTrue(map_id)
        maps = ui.list_maps()
        active_map = next((item for item in maps["maps"] if item["id"] == map_id), None)
        self.assertIsNotNone(active_map, f"completed map {map_id!r} was not listed")
        self.assertTrue(active_map["has_map"])
        self.assertTrue(active_map["has_graph"])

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
        self.assertGreater(details["scan_count"], 0)
        self.assertGreater(details["tag_count"], 0)
        completion_state = ui.wait_for_state("IDLE", paused=False)
        self.assertEqual("IDLE", completion_state["state"])
