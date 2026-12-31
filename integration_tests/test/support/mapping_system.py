"""Shared headless simulation, navigation and orchestration for mapping tests."""

import os
from pathlib import Path
import tempfile
import unittest

import launch_testing
import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import ExecuteProcess, IncludeLaunchDescription
from launch.logging import launch_config
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch_ros.actions import Node


def prepare_artifacts(scenario: str) -> Path:
    root = Path(os.environ.get("STOCKTAKE_ARTIFACT_ROOT", "artifacts")).resolve()
    root.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(dir=root)) / scenario
    logs = directory / "ros_logs"
    logs.mkdir(parents=True)
    os.environ["STOCKTAKE_ARTIFACT_DIR"] = str(directory)
    os.environ["ROS_LOG_DIR"] = str(logs)
    launch_config.log_dir = str(logs)
    print(f"Integration test artifacts: {directory}", flush=True)
    return directory


@launch_testing.post_shutdown_test()
class TestRecordedBag(unittest.TestCase):
    def test_recorded_bag(self):
        directory = Path(os.environ["STOCKTAKE_ARTIFACT_DIR"])
        bag = directory / "bag"
        metadata = yaml.safe_load((bag / "metadata.yaml").read_text())["rosbag2_bagfile_information"]
        self.assertEqual(metadata["storage_identifier"], "mcap")
        self.assertTrue(metadata["relative_file_paths"])
        for filename in metadata["relative_file_paths"]:
            self.assertGreater((bag / filename).stat().st_size, 0, filename)

        counts = {
            item["topic_metadata"]["name"]: item["message_count"]
            for item in metadata["topics_with_message_count"]
        }
        for topic in ("/clock", "/tf", "/tf_static", "/odom"):
            self.assertGreater(counts.get(topic, 0), 0, f"missing {topic} in {bag}")
        scans = directory / "rfid_scans.jsonl"
        if scans.exists():
            with scans.open() as stream:
                self.assertEqual(counts.get("/stocktake/rfid_scans", 0), sum(1 for _ in stream))


def record_bag(directory: Path, robot_type: str, *, mapping: bool) -> ExecuteProcess:
    topics = ["/clock", "/tf", "/tf_static", "/odom", "/rosout"]
    if robot_type == "stereo":
        topics.extend([
            "/camera/left/image_raw", "/camera/right/image_raw",
            "/camera/left/camera_info", "/camera/right/camera_info", "/camera/pointcloud",
        ])
    if mapping:
        topics.extend([
            "/cmd_vel", "/cmd_vel_smoothed",
            "/map", "/map_updates", "/stocktake/rfid_scans",
            "/explore/_action/feedback", "/explore/_action/status",
            "/navigate_to_pose/_action/feedback", "/navigate_to_pose/_action/status",
        ])
    if robot_type == "lidar":
        topics.extend(["/scan", "/initialpose", "/amcl_pose"])
    elif robot_type == "rgbd":
        topics.append("/camera/pointcloud")
    return ExecuteProcess(
        cmd=["ros2", "bag", "record", "--storage", "mcap",
             "--storage-preset-profile", "zstd_fast", "--use-sim-time",
             "--include-hidden-topics", "--output", str(directory / "bag"),
             "--topics", *topics],
        output="screen", sigterm_timeout="30", sigkill_timeout="10",
    )


def _merge_nav_parameters(stocktake_core_dir: str, robot_type: str, directory: Path) -> str:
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

    merged_file = directory / "nav2_params.yaml"
    with merged_file.open("w") as stream:
        yaml.safe_dump(merge(nav2_params, costmap_params), stream)
    return str(merged_file)


def mapping_system(robot_type: str, sensor_nodes: list, port: int) -> LaunchDescription:
    stocktake_core_dir = get_package_share_directory("stocktake_core")
    navigation_dir = (
        get_package_share_directory("nav2_bringup") if robot_type == "lidar" else stocktake_core_dir
    )
    explore_lite_dir = get_package_share_directory("explore_lite")
    directory = Path(os.environ["STOCKTAKE_ARTIFACT_DIR"])
    nav2_params_file = _merge_nav_parameters(stocktake_core_dir, robot_type, directory)

    simulation = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(os.path.join(stocktake_core_dir, "launch", "simulation.py")),
        launch_arguments={
            "robot_type": robot_type, "use_client": "false", "bypass_slam": "false",
            "artifact_dir": str(directory),
        }.items(),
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
        record_bag(directory, robot_type, mapping=True),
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
                "maps_directory": str(directory / "maps"),
                "use_sim_time": True, "host": "127.0.0.1", "port": port,
                "slam_toolbox_lifecycle_node": "/slam_toolbox" if robot_type == "lidar" else "",
                "amcl_lifecycle_node": "/amcl" if robot_type == "lidar" else "",
            }],
        ),
    ])
