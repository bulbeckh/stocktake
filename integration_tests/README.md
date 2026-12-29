# Stocktake integration tests

This ROS package contains system tests for installed Stocktake packages. Tests
must exercise public runtime behaviour and must not use source-relative paths.

The `lidar_stocktake` scenario starts a headless LIDAR system, creates a map
and route through the public WebSocket API, then performs stocktake using the
resulting real waypoint graph and RFID scanner service.

`test/support/websocket_ui_client.py` is a real test client for orchestration;
it is not a mocked WebSocket server and does not launch the frontend.

Run it from the workspace root:

```bash
source /opt/ros/jazzy/setup.bash
colcon build --packages-up-to stocktake_integration_tests --symlink-install
source install/setup.bash
colcon test --packages-select stocktake_integration_tests
colcon test-result --verbose
```
