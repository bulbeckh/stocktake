# Stocktake integration tests

This ROS package contains system tests for installed Stocktake packages. Tests
must exercise public runtime behaviour and must not use source-relative paths.

The `lidar_stocktake` scenario starts a headless LIDAR system, creates a map
and route through the public WebSocket API, then performs stocktake using the
resulting real waypoint graph and RFID scanner service.

The `rgbd_mapping` and `stereo_mapping` scenarios run Stella VSLAM and OctoMap
headlessly. Stereo uses `stereo_image_proc` to produce the point cloud. Both
check the projected occupancy grid and localisation, then start mapping
through the same WebSocket API. Each waits for `CONSTRUCTING_ROUTE` to finish
and the system to return to `IDLE`, then verifies that `list_maps` reports
both a saved map and a waypoint graph for the active map ID.

All three mapping scenarios send `start_stocktake` over the same WebSocket
connection used for mapping. They check that the system enters `NAVIGATING`, visits
every waypoint, records at least one RFID scan and detects at least one tag.
The stocktake must succeed and the system must return to unpaused `IDLE`.
All simulations run serially.

The `stereo_localization` scenario runs the stereo simulation, Stella VSLAM and
`stereo_image_proc` headlessly. It checks for fresh map-to-odometry transforms
and at least 5 point clouds per simulated second on `/camera/pointcloud` over
three simulated seconds. It verifies the left optical frame and checks that
the cloud contains points within 10 cm of the wall 2.3 m ahead of the camera.

`test/support/websocket_ui_client.py` is a real test client for orchestration;
it is not a mocked WebSocket server and does not launch the frontend.

Run it from the workspace root:

```bash
source /opt/ros/jazzy/setup.bash
source ../stocktake-vslam/install/setup.bash
colcon build --packages-up-to stocktake_integration_tests --symlink-install
source install/setup.bash
colcon test --packages-select stocktake_integration_tests
colcon test-result --verbose
```

In the dev container, build the separate Stella workspace once before sourcing
it. The image supplies the vocabulary at `/tmp/orb_vocab.fbow`.

```bash
cd /workspaces/stocktake-vslam
source /opt/ros/jazzy/setup.bash
colcon build --packages-select stella_vslam_ros --symlink-install
```

To run the full stereo scenario from the Stocktake workspace with both overlays sourced:

```bash
colcon test --packages-select stocktake_integration_tests --ctest-args -R stereo_mapping
```

## Local test artifacts

Each launch test prints its artifact path at startup. With the default Colcon
build directory, look under
`build/stocktake_integration_tests/artifacts/<run-id>/<scenario>/`.
Each invocation gets a fresh directory. A failed test leaves the files written
up to that point. The standard JUnit XML, launch output and Colcon logs remain
in `build/stocktake_integration_tests/test_results/`,
`build/stocktake_integration_tests/launch_test/` and
`log/latest_test/stocktake_integration_tests/` respectively.

| Path | Contents |
| --- | --- |
| `ros_logs/` | ROS node logs |
| `world/default.sdf` and `world/generate/out_generated.sdf` | World and generated store used by Gazebo |
| `rfid_ground_truth.json` | Tag UIDs, data, model names, positions in metres and orientations in degrees from the generated store |
| `bag/` | Zstd-compressed MCAP recording and `metadata.yaml` |
| `nav2_params.yaml` | Merged Nav2 and costmap parameters for mapping tests |
| `maps/<map_id>/` | `map.png`, `map.yaml`, `waypoint_graph.json`, `swagger_generated_graph.png` and `manifest.json` |
| `rfid_scans.jsonl` | One record per completed scan, including empty scans, with waypoint ID, simulation timestamp, tag UIDs, data and RSSI |

The mapping tests subscribe to the orchestration node's
`/stocktake/rfid_scans` topic during stocktake. They compare scan and observation
counts with the WebSocket result and check the waypoint IDs and tag UIDs against
the graph and inventory. Coverage is the percentage of inventory UIDs observed
at least once. The test prints coverage and requires at least one observation.
Repeated reads count towards observations only.

All bags include the simulation clock, transforms, odometry and ROS logs.
The mapping tests also request velocity commands, occupancy grids, exploration
and navigation action feedback and status, and RFID scans. LIDAR adds laser
scans and AMCL poses. RGBD adds the point cloud. Both stereo scenarios record
the two camera streams, their calibration and the point cloud. The shorter
`stereo_localization` test ends before mapping and stocktake.

Run the LIDAR test alone and inspect its bag using the printed directory.

```bash
colcon test --packages-select stocktake_integration_tests --ctest-args -R lidar_stocktake
colcon test-result --verbose
ros2 bag info <artifact-directory>/bag
```
