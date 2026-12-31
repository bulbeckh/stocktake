cmake_minimum_required(VERSION 3.8)
project(stocktake_integration_tests)

find_package(ament_cmake REQUIRED)

if(BUILD_TESTING)
  find_package(launch_testing_ament_cmake REQUIRED)
  # launch_testing imports launch-test files by path, without adding their
  # containing directory to sys.path.  Expose test/support as the `support`
  # package for the launch test.
  set(test_environment
    APPEND_ENV "PYTHONPATH=${CMAKE_CURRENT_SOURCE_DIR}/test"
    ENV "STOCKTAKE_ARTIFACT_ROOT=${CMAKE_CURRENT_BINARY_DIR}/artifacts")
  add_launch_test(test/test_lidar_stocktake.launch.py
    TIMEOUT 1800
    ${test_environment})
  add_launch_test(test/test_rgbd_mapping.launch.py
    TIMEOUT 1800
    ${test_environment})
  add_launch_test(test/test_stereo_mapping.launch.py
    TIMEOUT 1800
    ${test_environment})
  add_launch_test(test/test_stereo_localization.launch.py
    TIMEOUT 180
    ${test_environment})
  set_tests_properties(
    test_test_lidar_stocktake.launch.py
    test_test_rgbd_mapping.launch.py
    test_test_stereo_mapping.launch.py
    test_test_stereo_localization.launch.py
    PROPERTIES RUN_SERIAL TRUE)
endif()

ament_package()
