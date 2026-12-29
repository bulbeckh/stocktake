"""Shared headless simulation, navigation and orchestration for mapping tests."""

import os
import tempfile

import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch_ros.actions import Node


def _merge_nav_parameters(stocktake_core_dir: str, robot_type: str) -> str:
    with open(os.path.join(stocktake_core_dir, "config", "nav2_params.yaml")) as stream:
        nav2_params = yaml.safe_load(stream) or {}
    with open(os.path.join(stocktake_core_dir, "config", f"{robot_type}_costmaps.yaml")) as stream:
        costmap_params = yaml.safe_load(stream) or {}

    def merge(base: dict, override: dict) -> dict:
        result = dict(base)
        for key, value in override.items():
            if isinstance(result.get(key), dict) and isinstance(value, dict):
                result[key] = merge(result[key], value)
            else:
                result[key] = value
        return result

    merged_file = tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False)
    yaml.safe_dump(merge(nav2_params, costmap_params), merged_file)
    merged_file.close()
    return merged_file.name


def mapping_system(robot_type: str, sensor_nodes: list, port: int) -> LaunchDescription:
    stocktake_core_dir = get_package_share_directory("stocktake_core")
    navigation_dir = (
        get_package_share_directory("nav2_bringup") if robot_type == "lidar" else stocktake_core_dir
    )
    explore_lite_dir = get_package_share_directory("explore_lite")
    nav2_params_file = _merge_nav_parameters(stocktake_core_dir, robot_type)

    simulation = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(os.path.join(stocktake_core_dir, "launch", "simulation.py")),
        launch_arguments={"robot_type": robot_type, "use_client": "false", "bypass_slam": "false"}.items(),
    )
    navigation = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(os.path.join(navigation_dir, "launch", "navigation_launch.py")),
        launch_arguments={
            "namespace": "", "use_sim_time": "true", "autostart": "true",
            # nav2_bringup evaluates this argument inside PythonExpression;
            # use Python's boolean spelling rather than ROS's lowercase form.
            "params_file": nav2_params_file, "use_composition": "False",
            "use_respawn": "false", "container_name": "nav2_container",
        }.items(),
    )
    exploration = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(os.path.join(explore_lite_dir, "launch", "explore.launch.py")),
        launch_arguments={"namespace": "", "use_sim_time": "true"}.items(),
    )

    return LaunchDescription([
        simulation,
        Node(package="tf2_ros", executable="static_transform_publisher", name="base_link_robot_base_transform", arguments=["--frame-id", "base_link", "--child-frame-id", "robot_base"], parameters=[{"use_sim_time": True}]),
        *sensor_nodes,
        Node(package="nav2_map_server", executable="map_saver_server", name="map_saver", parameters=[nav2_params_file, {"use_sim_time": True}], output="screen"),
        Node(package="nav2_lifecycle_manager", executable="lifecycle_manager", name="lifecycle_manager_slam", parameters=[{"use_sim_time": True, "autostart": True, "node_names": ["map_saver"]}], output="screen"),
        navigation,
        exploration,
        Node(package="stocktake_nvidia_swagger", executable="server_node", name="swagger_graph_server", output="screen"),
        Node(
            package="stocktake_orchestration", executable="stocktake_orchestration",
            name="orchestration_node", output="screen",
            parameters=[{
                "use_sim_time": True, "host": "127.0.0.1", "port": port,
                "slam_toolbox_lifecycle_node": "/slam_toolbox" if robot_type == "lidar" else "",
                "amcl_lifecycle_node": "/amcl" if robot_type == "lidar" else "",
            }],
        ),
    ])
