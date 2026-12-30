"""End-to-end RGBD mapping, route construction, and stocktake launch test."""

from pathlib import Path

from launch import LaunchDescription
from launch.actions import IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
import launch_testing
from nav_msgs.msg import OccupancyGrid
from rclpy.qos import DurabilityPolicy, QoSProfile
from rclpy.time import Time
from tf2_ros import Buffer, TransformException, TransformListener

from support.mapping_system import TestRecordedBag, prepare_artifacts
from support.mapping_test import MappingTestCase


def generate_test_description():
    prepare_artifacts("rgbd_mapping")
    system_launch = Path(__file__).with_name("rgbd_mapping_system.launch.py")
    return LaunchDescription([
        IncludeLaunchDescription(PythonLaunchDescriptionSource(str(system_launch))),
        launch_testing.actions.ReadyToTest(),
    ])


class TestRgbdMapping(MappingTestCase):
    startup_timeout_seconds = 120.0
    websocket_url = "ws://127.0.0.1:19003/ws"

    def _wait_for_mapping_prerequisites(self):
        super()._wait_for_mapping_prerequisites()
        self.map_info = None
        self.probe.create_subscription(
            OccupancyGrid, "/map", self._on_map,
            QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL),
        )
        self.tf_buffer = Buffer(node=self.probe)
        self.listener = TransformListener(self.tf_buffer, self.probe)
        self._wait_until("a populated OctoMap projection on /map", lambda: self.map_info is not None)
        self._wait_until("the robot to be localised within the projected map", self._localization_ready)

    def _on_map(self, grid):
        if grid.header.frame_id == "map" and 0 in grid.data and 100 in grid.data:
            self.map_info = grid.info

    def _localization_ready(self):
        now = self.probe.get_clock().now()
        if now.nanoseconds == 0:
            return False
        try:
            self.tf_buffer.lookup_transform("map", "odom", now)
            # Wheel odometry trails /clock by a few milliseconds.
            robot = self.tf_buffer.lookup_transform("map", "robot_base", Time())
        except TransformException:
            return False
        if (now - Time.from_msg(robot.header.stamp)).nanoseconds > 500_000_000:
            return False
        pose = robot.transform.translation
        origin = self.map_info.origin.position
        return (
            0 <= pose.x - origin.x < self.map_info.width * self.map_info.resolution
            and 0 <= pose.y - origin.y < self.map_info.height * self.map_info.resolution
        )

    def test_rgbd_mapping(self):
        ui = self._start_and_complete_mapping()
        self._wait_for_route_construction(ui)
        self._run_and_verify_stocktake(ui)
