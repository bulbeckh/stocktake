"""End-to-end LIDAR mapping, route construction, and stocktake launch test."""

from pathlib import Path

from launch import LaunchDescription
from launch.actions import IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
import launch_testing
from lifecycle_msgs.msg import State
from lifecycle_msgs.srv import GetState
import rclpy

from support.mapping_system import TestRecordedBag, prepare_artifacts
from support.mapping_test import MappingTestCase


def generate_test_description():
    prepare_artifacts("lidar_stocktake")
    system_launch = Path(__file__).with_name("lidar_mapping_system.launch.py")
    return LaunchDescription([
        IncludeLaunchDescription(PythonLaunchDescriptionSource(str(system_launch))),
        launch_testing.actions.ReadyToTest(),
    ])


class TestLidarStocktake(MappingTestCase):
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
        self._wait_until("slam_toolbox to become active", lambda: self._lifecycle_state("/slam_toolbox") == State.PRIMARY_STATE_ACTIVE)
        self._wait_until("amcl to become inactive for mapping", lambda: self._lifecycle_state("/amcl") == State.PRIMARY_STATE_INACTIVE)

    def test_mapping_route_construction_and_stocktake(self):
        ui = self._start_and_complete_mapping()
        self._wait_for_route_construction(ui)
        self._run_and_verify_stocktake(ui)
