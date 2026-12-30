"""Check stereo localisation before the stereo point cloud pipeline is available."""

from pathlib import Path
from time import monotonic
import unittest

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
import launch_testing
import rclpy
from rclpy.time import Time
from tf2_ros import Buffer, TransformException, TransformListener

from support.mapping_system import TestRecordedBag, prepare_artifacts, record_bag


def generate_test_description():
    directory = prepare_artifacts("stereo_localization")
    launch_dir = Path(get_package_share_directory('stocktake_core')) / 'launch'
    return LaunchDescription([
        record_bag(directory, "stereo"),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(str(launch_dir / 'simulation.py')),
            launch_arguments={
                'robot_type': 'stereo', 'use_client': 'false', 'bypass_slam': 'false',
                'artifact_dir': str(directory),
            }.items(),
        ),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(str(launch_dir / 'vslam_launch.py')),
            launch_arguments={'robot_type': 'stereo', 'use_octomap': 'false'}.items(),
        ),
        launch_testing.actions.ReadyToTest(),
    ])


class TestStereoLocalization(unittest.TestCase):
    def test_stereo_tracking(self):
        rclpy.init()
        self.addCleanup(rclpy.shutdown)
        probe = rclpy.create_node('stereo_probe', parameter_overrides=[
            rclpy.parameter.Parameter('use_sim_time', value=True),
        ])
        self.addCleanup(probe.destroy_node)
        buffer = Buffer(node=probe)
        listener = TransformListener(buffer, probe)
        self.addCleanup(listener.unregister)

        deadline = monotonic() + 120.0
        first_stamp = None
        while monotonic() < deadline:
            rclpy.spin_once(probe, timeout_sec=0.1)
            now = probe.get_clock().now()
            if now.nanoseconds == 0:
                continue
            try:
                transform = buffer.lookup_transform('map', 'odom', Time())
                buffer.lookup_transform('map', 'base_link', now)
            except TransformException:
                continue

            stamp = Time.from_msg(transform.header.stamp)
            if first_stamp is None:
                first_stamp = stamp
            elif stamp > first_stamp:
                self.assertAlmostEqual(transform.transform.translation.z, 0.0, places=3)
                return
        self.fail('Timed out waiting for updated stereo map to odom transforms')
