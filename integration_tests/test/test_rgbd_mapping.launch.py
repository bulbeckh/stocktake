"""End-to-end RGBD mapping, route construction, and stocktake launch test."""

from pathlib import Path

from launch import LaunchDescription
from launch.actions import IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
import launch_testing

from support.mapping_system import TestRecordedBag, prepare_artifacts
from support.visual_mapping_test import VisualMappingTestCase


def generate_test_description():
    prepare_artifacts("rgbd_mapping")
    system_launch = Path(__file__).with_name("rgbd_mapping_system.launch.py")
    return LaunchDescription([
        IncludeLaunchDescription(PythonLaunchDescriptionSource(str(system_launch))),
        launch_testing.actions.ReadyToTest(),
    ])


class TestRgbdMapping(VisualMappingTestCase):
    websocket_url = "ws://127.0.0.1:19003/ws"
