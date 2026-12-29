cmake_minimum_required(VERSION 3.8)
project(stocktake_integration_tests)

find_package(ament_cmake REQUIRED)

if(BUILD_TESTING)
  find_package(launch_testing_ament_cmake REQUIRED)
  # launch_testing imports launch-test files by path, without adding their
  # containing directory to sys.path.  Expose test/support as the `support`
  # package for the launch test.
  add_launch_test(test/test_lidar_stocktake.launch.py
    TIMEOUT 1800
    APPEND_ENV "PYTHONPATH=${CMAKE_CURRENT_SOURCE_DIR}/test")
endif()

ament_package()
