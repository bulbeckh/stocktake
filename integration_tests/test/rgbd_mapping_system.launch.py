"""Headless RGBD mapping system under test, based on launch3's RGBD path."""

import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch_ros.actions import Node

from support.mapping_system import mapping_system


def generate_launch_description() -> LaunchDescription:
    stocktake_core_dir = get_package_share_directory("stocktake_core")
    camera = "store_layout/robotmodel/camera_front/camera"
    return mapping_system("rgbd", [
        Node(
            package="tf2_ros", executable="static_transform_publisher", name="base_front_camera",
            # camera_front link plus the camera sensor offset in robot-rgbd/robot.sdf.
            arguments=["--frame-id", "robot_base", "--child-frame-id", camera,
                       "--x", "0.2", "--y", "-0.05", "--z", "1.1"],
            parameters=[{"use_sim_time": True}],
        ),
        Node(
            package="tf2_ros", executable="static_transform_publisher", name="front_camera_optical",
            arguments=["--frame-id", camera, "--child-frame-id", "optical_camera_frame",
                       "--roll", "-1.57079632679", "--yaw", "-1.57079632679"],
            parameters=[{"use_sim_time": True}],
        ),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(os.path.join(stocktake_core_dir, "launch", "vslam_launch.py")),
            launch_arguments={"robot_type": "rgbd", "use_rviz": "false"}.items(),
        ),
    ], port=19003)
