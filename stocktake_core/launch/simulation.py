### Launchfile for simulation start

import json
import os
import shutil
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import (DeclareLaunchArgument, ExecuteProcess, GroupAction, IncludeLaunchDescription,
                            OpaqueFunction, RegisterEventHandler, SetEnvironmentVariable)
from launch.conditions import IfCondition, UnlessCondition
from launch.event_handlers import OnProcessExit, OnShutdown
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import EnvironmentVariable, LaunchConfiguration, PythonExpression
from launch_ros.actions import Node, SetParameter, SetRemap
from launch_ros.substitutions import FindPackageShare
from nav2_common.launch import RewrittenYaml

'''This simulation launch file launches all of our simulation (gazebo) nodes, processes, and assets.

We first generate the world using the 'generate_store.py' script.

We then launch:

    - Gazebo Server
    - Gazebo Client (optional)

    - Command Velocity Bridge
    - Odom Bridge (publishes on /odom)
    - Odom TF Bridge (publishes odom -> base_link on /tf)
    - Clock Bridge
    - RFID Scan Service Bridge (custom ros <-> gz service bridge)

If we are using LiDAR robot:
    - LiDAR Bridge

If we are using RGB-D robot:
    - Camera Colour Image Bridge
    - Camera Depth Image Bridge
    - Camera Depth PointCloud Bridge

If we are using Stereo RGB robot:
    - Camera Colour Left Bridge
    - Camera Colour Right Bridge
    - Camera Info Bridge
    - Stereo Disparity and Point Cloud Processing

If we are using Mono RGB robot:
    - Camera Colour Bridge

# TODO We have issues with this bypass_slam functionality
Lastly, if we are bypassing slam (during debug), we should be able to
retrieve robot pose (and compute map -> odom) directly. We launch:
    - Robot Pose Bridge
    - Pose TF Publisher'''

def _save_world_artifacts(world_file: Path, generated_store: Path, directory: Path):
    world = directory / "world"
    (world / "generate").mkdir(parents=True)
    store = world / "generate" / generated_store.name
    shutil.copy2(generated_store, store)
    # Keep the archived world usable after the temporary directory is removed.
    (world / world_file.name).write_text(
        world_file.read_text().replace(generated_store.as_uri(), "file://generate/out_generated.sdf")
    )

    tags = []
    for model in ET.parse(store).findall("./model/model"):
        plugin = model.find('plugin[@name="RFIDTagPlugin"]')
        if plugin is None:
            continue
        x, y, z, roll, pitch, yaw = map(float, model.findtext("pose").split())
        tags.append({
            "uid": plugin.findtext("uid"), "data": plugin.findtext("data"),
            "model": model.attrib["name"],
            "world_position_m": [x, y, z], "world_rpy_deg": [roll, pitch, yaw],
        })
    (directory / "rfid_ground_truth.json").write_text(json.dumps(tags, indent=2) + "\n")


def generate_launch_description() -> LaunchDescription:

    stocktake_core_dir = get_package_share_directory('stocktake_core')

    robot_type = LaunchConfiguration('robot_type')
    bypass_slam = LaunchConfiguration('bypass_slam')
    use_client = LaunchConfiguration('use_client')

    declare_robot_type_cmd = DeclareLaunchArgument(
        'robot_type',
        default_value='lidar',
        description='robot_type: lidar, rgbd, stereo, mono'
    )

    declare_use_client_cmd = DeclareLaunchArgument(
        'use_client',
        default_value='true',
        description='Whether we launch the gazebo client (as opposed to just the server)'
    )

    declare_bypass_slam_cmd = DeclareLaunchArgument(
        'bypass_slam',
        default_value='true',
        description='Set to true to publish map -> odom transform using gazebo world pose rather than through a slam node (lidar or vslam). Used for testing/debug.'
    )

    # Each run gets its own world, including the generated robot and RFID layout.
    world_dir = tempfile.TemporaryDirectory(prefix='stocktake-world-')
    os.mkdir(os.path.join(world_dir.name, 'generate'))
    world_file = Path(world_dir.name) / 'default.sdf'
    generated_store = Path(world_dir.name) / 'generate' / 'out_generated.sdf'
    # Gazebo searches GZ_SIM_RESOURCE_PATH before resolving a relative include.
    template = (Path(stocktake_core_dir) / 'worlds' / 'default.sdf').read_text()
    world_file.write_text(template.replace('file://generate/out_generated.sdf', generated_store.as_uri()))
    generate_world_cmd = ExecuteProcess(
        cmd=['python3',
             os.path.join(stocktake_core_dir, 'worlds', 'generate', 'generate_store.py'),
             LaunchConfiguration('robot_type'),
             str(generated_store),
             'randomseed',
        ],
        cwd=world_dir.name,
        output='screen'
    )

    gazebo_server = ExecuteProcess(
        cmd=['gz', 'sim', '-v4', '-r', '-s', str(world_file)],
        output='screen',
    )

    gazebo_client = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(
            os.path.join(get_package_share_directory('ros_gz_sim'), 'launch', 'gz_sim.launch.py')
        ),
        launch_arguments={'gz_args': ['-v4 -g ']}.items(),
        condition=IfCondition(use_client),
    )

    ## x. ROS-GZ Bridges
    lidar_bridge_cmd = Node(
            condition=IfCondition(PythonExpression(["'", LaunchConfiguration('robot_type'), "' == 'lidar' "])),
            package='ros_gz_bridge',
            executable='parameter_bridge',
            name='lidar_bridge',
            output='screen',
            arguments=[
                '/lidar@sensor_msgs/msg/LaserScan[gz.msgs.LaserScan',
            ],
            parameters=[
                {'use_sim_time': True,
                 'expand_gz_topic_names': True,
                 'override_frame_id': 'robot_lidar'}
            ],
            remappings=[
                ('/lidar', '/scan'),
            ],
    )

    cmd_vel_bridge_cmd = Node(
            package='ros_gz_bridge',
            executable='parameter_bridge',
            name='cmd_vel_bridge',
            output='screen',
            arguments=[
                '/model/robotmodel/cmd_vel@geometry_msgs/msg/Twist]gz.msgs.Twist'
            ],
            parameters=[
                {'use_sim_time': True}
            ],
            remappings=[
                ## NOTE Need to do this since we turned off collision monitor
                #('/model/robotmodel/cmd_vel', '/cmd_vel'),
                ('/model/robotmodel/cmd_vel', '/cmd_vel_smoothed'),
            ]
    )

    odom_bridge_cmd = Node(
            package='ros_gz_bridge',
            executable='parameter_bridge',
            name='odom_bridge',
            output='screen',
            arguments=[
                '/model/robotmodel/odometry@nav_msgs/msg/Odometry[gz.msgs.Odometry'
            ],
            parameters=[
                {'use_sim_time': True}
            ],
            remappings=[
                ('/model/robotmodel/odometry', '/odom'),
            ]
    )

    odom_tf_bridge_cmd = Node(
            package='ros_gz_bridge',
            executable='parameter_bridge',
            name='odom_tf_bridge',
            output='screen',
            arguments=[
                '/tf@tf2_msgs/msg/TFMessage[gz.msgs.Pose_V'
            ],
            parameters=[
                {'use_sim_time': True}
            ],
    )

    clock_bridge_cmd = Node(
            package='ros_gz_bridge',
            executable='parameter_bridge',
            name='clock_bridge',
            output='screen',
            arguments=[
                '/clock@rosgraph_msgs/msg/Clock[gz.msgs.Clock'
            ],
            parameters=[
                {'use_sim_time': True}
            ],
    )

    ## Camera bridges
    '''We run a sub-set of these bridges, dependent on our camera array. Stella-vslam expects images published on the following
    topics:

    Mono: /camera/image_raw
    Stereo: /camera/left/image_raw and /camera/right/image_raw
    RGB-D: /camera/color/image_raw and /camera/depth/image_raw

    Stereo also publishes /camera/left/camera_info and /camera/right/camera_info.'''

    ### RGB-D bridges
    rgbd_color_bridge_cmd = Node(
            condition=IfCondition(PythonExpression(["'", LaunchConfiguration('robot_type'), "' == 'rgbd' "])),
            package="ros_gz_bridge",
            executable="parameter_bridge",
            name="rgbd_color_bridge",
            output="screen",
            arguments=[
                '/world/default/model/store_layout/model/robotmodel/link/camera_front/sensor/camera/image@sensor_msgs/msg/Image[gz.msgs.Image'
            ],
            parameters=[{
                "use_sim_time": True,
                "override_frame_id": "optical_camera_frame",
            }],
            remappings=[
                (
                    "/world/default/model/store_layout/model/robotmodel/link/camera_front/sensor/camera/image",
                    "/camera/color/image_raw",
                ),
            ],
    )

    rgbd_depth_bridge_cmd = Node(
            condition=IfCondition(PythonExpression(["'", LaunchConfiguration('robot_type'), "' == 'rgbd' "])),
            package="ros_gz_bridge",
            executable="parameter_bridge",
            name="rgbd_depth_bridge",
            output="screen",
            arguments=[
                '/world/default/model/store_layout/model/robotmodel/link/camera_front/sensor/camera/depth_image@sensor_msgs/msg/Image[gz.msgs.Image'
            ],
            parameters=[{
                "use_sim_time": True,
                "override_frame_id": "optical_camera_frame",
            }],
            remappings=[
                (
                    "/world/default/model/store_layout/model/robotmodel/link/camera_front/sensor/camera/depth_image",
                    "/camera/depth/image_raw",
                ),
            ],
    )

    rgbd_pointcloud_bridge_cmd = Node(
            condition=IfCondition(PythonExpression(["'", LaunchConfiguration('robot_type'), "' == 'rgbd' "])),
            package='ros_gz_bridge',
            executable='parameter_bridge',
            name='rgbd_pointcloud_bridge',
            output='screen',
            arguments=[
                '/world/default/model/store_layout/model/robotmodel/link/camera_front/sensor/camera/points@sensor_msgs/msg/PointCloud2[gz.msgs.PointCloudPacked',
            ],
            parameters=[{
                'use_sim_time': True,
                'qos_overrides./points.publisher.reliability': 'best_effort',
                'qos_overrides./points.publisher.durability': 'volatile',
                'qos_overrides./points.publisher.history': 'keep_last',
                'qos_overrides./points.publisher.depth': 1,
                #"override_frame_id": "optical_camera_frame",
            }],
            remappings=[
                ('/world/default/model/store_layout/model/robotmodel/link/camera_front/sensor/camera/points',
                 '/camera/pointcloud'),
            ],
    )

    ### Stereo bridges
    stereo_only = IfCondition(PythonExpression(["'", robot_type, "' == 'stereo'"]))
    stereo_sensor_path = '/world/default/model/store_layout/model/robotmodel/link/camera_front/sensor'
    stereo_left_bridge_cmd = Node(
            condition=stereo_only,
            package="ros_gz_image",
            executable="image_bridge",
            name="left_camera_image_bridge",
            output="screen",
            arguments=[
                f'{stereo_sensor_path}/left_camera/image'
            ],
            parameters=[{"use_sim_time": True}],
            remappings=[
                (
                    f'{stereo_sensor_path}/left_camera/image',
                    "/camera/left/image_raw",
                ),
            ],
    )

    stereo_right_bridge_cmd = Node(
            condition=stereo_only,
            package="ros_gz_image",
            executable="image_bridge",
            name="right_camera_image_bridge",
            output="screen",
            arguments=[
                f'{stereo_sensor_path}/right_camera/image'
            ],
            parameters=[{"use_sim_time": True}],
            remappings=[
                (
                    f'{stereo_sensor_path}/right_camera/image',
                    "/camera/right/image_raw",
                ),
            ],
    )

    stereo_info_bridge_cmd = Node(
        condition=stereo_only,
        package='ros_gz_bridge',
        executable='parameter_bridge',
        name='stereo_camera_info_bridge',
        output='screen',
        arguments=[
            f'{stereo_sensor_path}/{side}_camera/camera_info@sensor_msgs/msg/CameraInfo[gz.msgs.CameraInfo'
            for side in ('left', 'right')
        ],
        remappings=[
            (f'{stereo_sensor_path}/{side}_camera/camera_info', f'/camera/{side}/camera_info')
            for side in ('left', 'right')
        ],
        parameters=[{'use_sim_time': True}],
    )

    stereo_processing_cmd = GroupAction(
        condition=stereo_only,
        actions=[
            # Keep OpenCV loaded while the component container shuts down its worker threads.
            SetEnvironmentVariable(
                'LD_PRELOAD',
                ['libopencv_calib3d.so ', EnvironmentVariable('LD_PRELOAD', default_value='')],
            ),
            SetParameter(name='use_sim_time', value=True),
            SetParameter(name='queue_size', value=30),
            SetRemap(src='/camera/points2', dst='/camera/pointcloud'),
            IncludeLaunchDescription(
                PythonLaunchDescriptionSource([
                    FindPackageShare('stereo_image_proc'), '/launch/stereo_image_proc.launch.py',
                ]),
                launch_arguments={
                    'namespace': 'camera',
                    'launch_image_proc': 'true',
                    'approximate_sync': 'false',
                    'avoid_point_cloud_padding': 'true',
                }.items(),
            ),
        ],
    )

    ### Mono bridges
    mono_bridge_cmd = Node(
            condition=IfCondition(PythonExpression(["'", LaunchConfiguration('robot_type'), "' == 'mono' "])),
            package="ros_gz_image",
            executable="image_bridge",
            name="mono_image_bridge",
            output="screen",
            arguments=[
                '/world/default/model/store_layout/model/robotmodel/link/camera_front/sensor/camera/image'
            ],
            parameters=[{"use_sim_time": True}],
            remappings=[
                (
                    "/world/default/model/store_layout/model/robotmodel/link/camera_front/sensor/camera/image",
                    "/camera/image_raw",
                ),
            ],
    )

    ## TODO Produce a point cloud from the mono image stream.

    ## Gazebo RFID Scan service bridge (custom)
    rfid_scan_service_bridge = Node(
            package="ros_gz_bridge",
            executable="parameter_bridge",
            name="scan_service_bridge",
            output="screen",
            arguments=[
                '/rfid_scanner/scan_request@gazebo_rfid_plugin/srv/RFIDScan@gz.msgs.Empty@gz.custom_msgs.RFIDScanResponse'
                ],
            parameters=[{"use_sim_time": True}],
    )

    ## SLAM Bypasses (publishing of robot pose in gz map frame as map -> odom tf)
    robot_pose_tf_publisher = Node(
            condition=IfCondition(LaunchConfiguration('bypass_slam')),
            package='robot_pose_pub',
            executable='model_pose_to_map_odom',
            name='robot_pose_tf_publisher',
            output='screen',
            parameters=[{
                'input_topic': '/model_pose',
                'keep_every_n': 1,
                'robot_base_frame_id': 'robot_base',
                'x_offset': -10.0,
                'y_offset': -1.0,
            }]
    )

    robot_pose_bridge = Node(
            condition=IfCondition(LaunchConfiguration('bypass_slam')),
            package="ros_gz_bridge",
            executable="parameter_bridge",
            name="robot_pose_bridge",
            output="screen",
            arguments=[
                '/model/othermodel/model/robotmodel/pose@geometry_msgs/msg/TransformStamped[gz.msgs.Pose'
            ],
            parameters=[{
                "use_sim_time": True,
            }],
            remappings=[
                (
                    "/model/othermodel/model/robotmodel/pose",
                    "/model_pose"
                ),
            ],
    )

    ld = LaunchDescription()

    ld.add_action(DeclareLaunchArgument("artifact_dir", default_value=""))
    ld.add_action(declare_robot_type_cmd)
    ld.add_action(declare_use_client_cmd)
    ld.add_action(declare_bypass_slam_cmd)

    def start_gazebo(event, context):
        if event.returncode != 0:
            raise RuntimeError('Failed to generate the Gazebo world')
        artifact_dir = LaunchConfiguration("artifact_dir").perform(context)
        if artifact_dir:
            _save_world_artifacts(world_file, generated_store, Path(artifact_dir))
        return [gazebo_server]

    ld.add_action(RegisterEventHandler(OnShutdown(on_shutdown=lambda event, context: world_dir.cleanup())))
    ld.add_action(RegisterEventHandler(OnProcessExit(target_action=generate_world_cmd, on_exit=start_gazebo)))
    ld.add_action(gazebo_client)
    ld.add_action(generate_world_cmd)

    # Standard bridges
    ld.add_action(lidar_bridge_cmd)
    ld.add_action(clock_bridge_cmd)
    ld.add_action(odom_bridge_cmd)
    ld.add_action(odom_tf_bridge_cmd)
    ld.add_action(cmd_vel_bridge_cmd)

    # Camera bridges
    ld.add_action(rgbd_color_bridge_cmd)
    ld.add_action(rgbd_depth_bridge_cmd)
    ld.add_action(rgbd_pointcloud_bridge_cmd)
    ld.add_action(stereo_left_bridge_cmd)
    ld.add_action(stereo_right_bridge_cmd)
    ld.add_action(stereo_info_bridge_cmd)
    ld.add_action(stereo_processing_cmd)
    ld.add_action(mono_bridge_cmd)

    # Robot pose bridges
    ld.add_action(robot_pose_tf_publisher)
    ld.add_action(robot_pose_bridge)

    ## Scan service bridge
    ld.add_action(rfid_scan_service_bridge)

    return ld
