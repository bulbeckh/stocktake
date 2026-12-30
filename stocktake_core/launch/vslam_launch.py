import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration, PythonExpression
from launch_ros.actions import Node


def launch_stella(context, stocktake_core_dir):
    stereo = LaunchConfiguration('robot_type').perform(context) == 'stereo'
    config = 'gz_camera_stereo.yaml' if stereo else 'gz_camera_rgbd.yaml'
    arguments = [
        '-v', '/tmp/orb_vocab.fbow',
        '-c', os.path.join(stocktake_core_dir, 'config', config),
        '--viewer', 'none' if stereo else 'iridescence_viewer',
    ]
    if stereo:
        arguments.append('--rectify')

    stella = Node(
        package='stella_vslam_ros',
        executable='run_slam',
        name='stella_vslam_node',
        output='screen',
        arguments=arguments,
        parameters=[{
            'publish_tf': True,
            'odom2d': stereo,
            'camera_frame': 'optical_camera_frame',
            'use_sim_time': True,
            'transform_tolerance': 1.5,
        }],
    )
    if not stereo:
        return [stella]

    # Stella looks up the left image's frame ID for the rectified pose.
    # Rectification removes the sensor pitch but preserves its optical centre.
    left_camera = Node(
        package='tf2_ros',
        executable='static_transform_publisher',
        name='base_stereo_left_optical',
        arguments=[
            '--frame-id', 'base_link',
            '--child-frame-id', 'store_layout/robotmodel/camera_front/left_camera',
            '--x', '0.2', '--y', '0.05', '--z', '1.1',
            '--roll', '-1.57079632679', '--yaw', '-1.57079632679',
        ],
        parameters=[{'use_sim_time': True}],
    )
    return [left_camera, stella]


def generate_launch_description() -> LaunchDescription:
    stocktake_core_dir = get_package_share_directory('stocktake_core')

    declare_robot_type_cmd = DeclareLaunchArgument(
        'robot_type',
        default_value='lidar',
        description='robot_type: lidar, rgbd, stereo, mono'
    )

    declare_use_rviz_cmd = DeclareLaunchArgument('use_rviz', default_value='false')
    declare_use_octomap_cmd = DeclareLaunchArgument('use_octomap', default_value='true')

    ## Octomap nodes (only run when not using 'lidar' robot_type)
    # NOTE occupancy_{min,max}_z is used to generate the 2D occupancy grid projection - need to decide on range to use
    octomap_node_cmd = Node(
            condition=IfCondition(PythonExpression([
                "'", LaunchConfiguration('robot_type'), "' != 'lidar' and '",
                LaunchConfiguration('use_octomap'), "'.lower() == 'true'",
            ])),
            package='octomap_server',
            executable='octomap_server_node',
            name='octomap_server',
            #output='screen',
            remappings=[
                ('cloud_in', '/camera/pointcloud'),
                ('projected_map', '/map'),
                ('projected_map_updates', '/map_updates'),
            ],
            parameters=[{
                'occupancy_max_z': 1.0,
                'occupancy_min_z': -1.0,
                # The forward camera's first cloud starts ahead of the robot.
                'min_x_size': 8.0,
                'min_y_size': 8.0,
                'base_frame_id': 'robot_base',
                'use_sim_time': True,
            }],
    )

    # TODO Either fix the LD_PRELOAD workaround (via patch) or retrieve lib directory differentely
    octomap_rviz_cmd = Node(
            condition=IfCondition(LaunchConfiguration('use_rviz')),
            package='rviz2',
            executable='rviz2',
            name='rviz2',
            output='screen',
            arguments=['-d', os.path.join(stocktake_core_dir, 'config', 'octomap.rviz')],
            additional_env={
                'LD_PRELOAD': '/usr/lib/x86_64-linux-gnu/liboctomap.so'
            }
    )

    # Create the launch description and populate
    ld = LaunchDescription()

    ld.add_action(declare_robot_type_cmd)
    ld.add_action(declare_use_rviz_cmd)
    ld.add_action(declare_use_octomap_cmd)
    ld.add_action(OpaqueFunction(function=launch_stella, args=[stocktake_core_dir]))
    ld.add_action(octomap_node_cmd)
    ld.add_action(octomap_rviz_cmd)

    return ld
