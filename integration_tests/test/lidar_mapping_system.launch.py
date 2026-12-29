"""Headless LIDAR mapping system under test, based on launch3's LIDAR path."""

import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch_ros.actions import Node

from support.mapping_system import mapping_system


def generate_launch_description() -> LaunchDescription:
    stocktake_core_dir = get_package_share_directory("stocktake_core")
    return mapping_system("lidar", [
        Node(package="tf2_ros", executable="static_transform_publisher", name="base_lidar_static_transform", arguments=["--frame-id", "robot_base", "--child-frame-id", "robot_lidar"], parameters=[{"use_sim_time": True}]),
        Node(package="slam_toolbox", executable="sync_slam_toolbox_node", name="slam_toolbox", parameters=[os.path.join(stocktake_core_dir, "config", "slam_toolbox.yaml"), {"use_sim_time": True}], output="screen"),
        Node(package="nav2_amcl", executable="amcl", name="amcl", parameters=[os.path.join(stocktake_core_dir, "config", "amcl.yaml"), {"use_sim_time": True}], remappings=[("/tf", "tf"), ("/tf_static", "tf_static")], output="screen"),
    ], port=19002)
