# Stocktake integration tests

This ROS package contains system tests for installed Stocktake packages. Tests
must exercise public runtime behaviour and must not use source-relative paths.

The `lidar_stocktake` scenario starts a headless LIDAR system, creates a map
and route through the public WebSocket API, then performs stocktake using the
resulting real waypoint graph and RFID scanner service.

The `rgbd_mapping` scenario runs Stella VSLAM and OctoMap headlessly. It
checks the projected occupancy grid and localisation, starts mapping through
the same WebSocket API and stops at the transition to `CONSTRUCTING_ROUTE`.
The two simulations run serially.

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

To run just the RGBD test from the Stocktake workspace with both overlays sourced:

```bash
colcon test --packages-select stocktake_integration_tests --ctest-args -R rgbd_mapping
```
