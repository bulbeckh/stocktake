"""Headless stereo mapping with the simulated stereo cloud and Stella VSLAM."""

from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource

from support.mapping_system import mapping_system


def generate_launch_description() -> LaunchDescription:
    launch_dir = Path(get_package_share_directory("stocktake_core")) / "launch"
    vslam = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(str(launch_dir / "vslam_launch.py")),
        launch_arguments={
            "robot_type": "stereo", "use_rviz": "false", "use_octomap": "true",
        }.items(),
    )
    return mapping_system("stereo", [vslam], port=19004)
