"""Check stereo localisation and metric depth in the same Gazebo simulation."""

from pathlib import Path
from struct import unpack_from
from time import monotonic
import unittest

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
import launch_testing
import numpy as np
import rclpy
from rclpy.serialization import deserialize_message
from rclpy.time import Time
from sensor_msgs.msg import PointCloud2
from sensor_msgs_py.point_cloud2 import read_points
from tf2_ros import Buffer, TransformException, TransformListener

from support.mapping_system import TestRecordedBag, prepare_artifacts, record_bag


def generate_test_description():
    directory = prepare_artifacts("stereo_localization")
    launch_dir = Path(get_package_share_directory('stocktake_core')) / 'launch'
    return LaunchDescription([
        record_bag(directory, "stereo", mapping=False),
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
    def setUp(self):
        rclpy.init()
        self.addCleanup(rclpy.shutdown)
        self.probe = rclpy.create_node('stereo_probe', parameter_overrides=[
            rclpy.parameter.Parameter('use_sim_time', value=True),
        ])
        self.addCleanup(self.probe.destroy_node)
        self.buffer = Buffer(node=self.probe)
        listener = TransformListener(self.buffer, self.probe)
        self.addCleanup(listener.unregister)

    def test_stereo_tracking(self):
        deadline = monotonic() + 120.0
        first_stamp = None
        while monotonic() < deadline:
            rclpy.spin_once(self.probe, timeout_sec=0.1)
            now = self.probe.get_clock().now()
            if now.nanoseconds == 0:
                continue
            try:
                transform = self.buffer.lookup_transform('map', 'odom', Time())
                self.buffer.lookup_transform('map', 'base_link', now)
            except TransformException:
                continue

            stamp = Time.from_msg(transform.header.stamp)
            if first_stamp is None:
                first_stamp = stamp
            elif stamp > first_stamp:
                self.assertAlmostEqual(transform.transform.translation.z, 0.0, places=3)
                return
        self.fail('Timed out waiting for updated stereo map to odom transforms')

    def test_stereo_pointcloud(self):
        stamps = []
        latest = None

        def receive_cloud(cloud):
            nonlocal latest
            latest = cloud
            # Read the CDR header stamp without deserialising a 16 MB cloud on every callback.
            byte_order = '<' if cloud[1] & 1 else '>'
            seconds, nanoseconds = unpack_from(byte_order + 'iI', cloud, 4)
            stamps.append(seconds * 1_000_000_000 + nanoseconds)

        self.probe.create_subscription(
            PointCloud2, '/camera/pointcloud', receive_cloud, 10, raw=True,
        )
        deadline = monotonic() + 60.0
        while monotonic() < deadline:
            rclpy.spin_once(self.probe, timeout_sec=0.1)
            if len(stamps) >= 2 and stamps[-1] - stamps[0] >= 3_000_000_000:
                break
        else:
            self.fail(f'Timed out collecting three simulated seconds of clouds ({len(stamps)} received)')

        self.assertTrue(all(a < b for a, b in zip(stamps, stamps[1:])), 'Cloud timestamps must increase')
        elapsed = (stamps[-1] - stamps[0]) / 1e9
        rate = (len(stamps) - 1) / elapsed
        print(f'Stereo point cloud: {rate:.2f} Hz over {elapsed:.2f} simulated seconds', flush=True)
        self.assertGreaterEqual(rate, 5.0, 'Stereo cloud rate below the local costmap update rate')

        latest = deserialize_message(latest, PointCloud2)
        self.assertEqual(latest.header.frame_id, 'store_layout/robotmodel/camera_front/left_camera')
        optical = self.buffer.lookup_transform(
            'base_link', latest.header.frame_id, Time.from_msg(latest.header.stamp),
        )
        self.assertAlmostEqual(optical.transform.translation.x, 0.2, places=3)
        self.assertAlmostEqual(optical.transform.translation.y, 0.05, places=3)
        self.assertAlmostEqual(optical.transform.translation.z, 1.1, places=3)
        # The optical +Z axis must point along the robot's forward +X axis.
        rotation = optical.transform.rotation
        forward = 2 * (rotation.x * rotation.z + rotation.w * rotation.y)
        self.assertAlmostEqual(forward, 1.0, places=3)

        # The store starts the robot at x=5 m facing the wall at x=7.5 m.
        # The camera is 0.2 m forward. Check the central view to exclude side shelves.
        points = read_points(latest, field_names=('x', 'y', 'z')).reshape(latest.height, latest.width)
        row, column = latest.height // 4, latest.width // 4
        center = points[row:-row, column:-column]
        valid = np.isfinite(center['x']) & np.isfinite(center['y']) & np.isfinite(center['z'])
        wall = valid & (np.abs(center['z'] - 2.3) < 0.1)
        self.assertGreater(np.count_nonzero(wall), 1000, 'Expected points on the wall 2.3 m ahead')
