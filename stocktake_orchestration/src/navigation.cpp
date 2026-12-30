#include "stocktake_orchestration2/websocket_orchestration_node.hpp"

#include <chrono>
#include <cmath>
#include <cstdint>
#include <unordered_map>
#include <utility>

#include <boost/asio/post.hpp>

namespace stocktake_orchestration2
{

void WebsocketOrchestrationNode::wait_for_localization(
  std::chrono::steady_clock::time_point deadline)
{
  const auto current_time = now();
  const auto pose_stamp = amcl_pose_stamp_ns_.load();
  const auto pose_time = rclcpp::Time(pose_stamp, current_time.get_clock_type());
  if (pose_stamp > initial_pose_sent_ns_ && pose_time <= current_time &&
    current_time - pose_time < rclcpp::Duration::from_seconds(1.0) &&
    tf_buffer_.canTransform("map", "odom", current_time))
  {
    RCLCPP_INFO(get_logger(), "AMCL pose and current map to odom transform available");
    run_navigation_workflow();
    return;
  }
  if (std::chrono::steady_clock::now() >= deadline) {
    mark_navigation_complete(
      false, "Timed out waiting for AMCL pose and current map to odom transform.");
    return;
  }
  localization_timer_.expires_after(std::chrono::milliseconds(50));
  localization_timer_.async_wait(
    [this, deadline](const boost::system::error_code & error) {
      if (!error) {
        wait_for_localization(deadline);
      }
    });
}

void WebsocketOrchestrationNode::run_navigation_workflow()
{
  geometry_msgs::msg::TransformStamped current_transform;
  if (!lookup_robot_transform_in_map(current_transform)) {
    mark_navigation_complete(false, "Unable to determine the robot pose in the map frame.");
    return;
  }

  RCLCPP_INFO(
    get_logger(),
    "Current robot pose in map frame: x=%.3f y=%.3f z=%.3f qx=%.3f qy=%.3f qz=%.3f qw=%.3f",
    current_transform.transform.translation.x,
    current_transform.transform.translation.y,
    current_transform.transform.translation.z,
    current_transform.transform.rotation.x,
    current_transform.transform.rotation.y,
    current_transform.transform.rotation.z,
    current_transform.transform.rotation.w);

  const auto * closest_node = find_closest_node(
    current_transform.transform.translation.x,
    current_transform.transform.translation.y);

  if (closest_node == nullptr) {
    RCLCPP_WARN(get_logger(), "No waypoint nodes are available in the stored graph");
    mark_navigation_complete(false, "No waypoint nodes are available in the stored graph.");
    return;
  }

  RCLCPP_INFO(
    get_logger(),
    "Closest graph node to current position: id=%u world_x=%.3f world_y=%.3f pixel_x=%d pixel_y=%d node_type=%s",
    closest_node->id,
    closest_node->world_x,
    closest_node->world_y,
    closest_node->pixel_x,
    closest_node->pixel_y,
    closest_node->node_type.c_str());

  navigation_current_world_x_ = current_transform.transform.translation.x;
  navigation_current_world_y_ = current_transform.transform.translation.y;
  continue_navigation_workflow();
}

void WebsocketOrchestrationNode::continue_navigation_workflow()
{
  if (state_ != WorkflowState::NAVIGATING) {
    RCLCPP_WARN(
      get_logger(), "Cannot continue navigation workflow while in state %s",
      state_to_string(state_).c_str());
    return;
  }

  if (paused_) {
    RCLCPP_WARN(get_logger(), "Navigation workflow is paused; not sending the next goal");
    return;
  }

  const auto * next_node = find_next_navigation_node();
  if (next_node == nullptr) {
    log_rfid_scan_summary();
    if (!failed_navigation_node_ids_.empty()) {
      mark_navigation_complete(
        false, "Navigation aborted twice for " +
        std::to_string(failed_navigation_node_ids_.size()) + " waypoint(s).");
      return;
    }
    RCLCPP_INFO(get_logger(), "All waypoint nodes have been visited");
    mark_navigation_complete(true);
    return;
  }

  RCLCPP_INFO(
    get_logger(),
    "[%zu/%zu nodes] Greedy navigation selected node: id=%u world_x=%.3f world_y=%.3f pixel_x=%d pixel_y=%d node_type=%s",
    visited_navigation_node_ids_.size(),
    stored_waypoint_graph_.nodes_by_id.size(),
    next_node->id,
    next_node->world_x,
    next_node->world_y,
    next_node->pixel_x,
    next_node->pixel_y,
    next_node->node_type.c_str());

  send_navigation_goal_to_node(*next_node);
}

void WebsocketOrchestrationNode::send_navigation_goal_to_node(const StoredWaypointNode & node)
{
  if (!navigate_to_pose_client_->wait_for_action_server(std::chrono::seconds(0))) {
    RCLCPP_ERROR(get_logger(), "NavigateToPose action server /navigate_to_pose is not available");
    mark_navigation_complete(false, "NavigateToPose action server is not available.");
    return;
  }

  NavigateToPose::Goal goal;
  goal.pose.header.frame_id = "map";
  goal.pose.header.stamp = now();
  goal.pose.pose.position.x = node.world_x;
  goal.pose.pose.position.y = node.world_y;
  goal.pose.pose.position.z = 0.0;
  goal.pose.pose.orientation.x = 0.0;
  goal.pose.pose.orientation.y = 0.0;
  goal.pose.pose.orientation.z = 0.0;
  goal.pose.pose.orientation.w = 1.0;

  RCLCPP_INFO(
    get_logger(),
    "Sending nav goal: node_id=%u goal_x=%.3f goal_y=%.3f pixel_x=%d pixel_y=%d node_type=%s",
    node.id,
    goal.pose.pose.position.x,
    goal.pose.pose.position.y,
    node.pixel_x,
    node.pixel_y,
    node.node_type.c_str());

  rclcpp_action::Client<NavigateToPose>::SendGoalOptions options;
  options.goal_response_callback =
    [this, node](const NavigateToPoseGoalHandle::SharedPtr & goal_handle) {
      if (!goal_handle) {
        RCLCPP_ERROR(get_logger(), "NavigateToPose goal was rejected for node_id=%u", node.id);
        mark_navigation_complete(false, "NavigateToPose goal was rejected.");
        return;
      }

      RCLCPP_INFO(get_logger(), "NavigateToPose goal accepted for node_id=%u", node.id);
    };
  options.result_callback =
    [this, node](const NavigateToPoseGoalHandle::WrappedResult & result) {
      handle_navigation_goal_result(node, result);
    };

  navigate_to_pose_client_->async_send_goal(goal, options);
}

void WebsocketOrchestrationNode::handle_navigation_goal_result(
  const StoredWaypointNode & node,
  const NavigateToPoseGoalHandle::WrappedResult & result)
{
  if (result.code == rclcpp_action::ResultCode::SUCCEEDED ||
    result.code == rclcpp_action::ResultCode::ABORTED)
  {
    // An aborted goal may have moved the robot partway to the waypoint.
    geometry_msgs::msg::TransformStamped current_transform;
    if (lookup_robot_transform_in_map(current_transform)) {
      navigation_current_world_x_ = current_transform.transform.translation.x;
      navigation_current_world_y_ = current_transform.transform.translation.y;
    } else if (result.code == rclcpp_action::ResultCode::SUCCEEDED) {
      navigation_current_world_x_ = node.world_x;
      navigation_current_world_y_ = node.world_y;
    }
  }

  switch (result.code) {
    case rclcpp_action::ResultCode::SUCCEEDED: {
        RCLCPP_INFO(get_logger(), "NavigateToPose succeeded for node_id=%u", node.id);
        visited_navigation_node_ids_.insert(node.id);

        deferred_navigation_node_ids_.erase(node.id);
        request_rfid_scan_at_node(node);
        return;
      }
    case rclcpp_action::ResultCode::ABORTED:
      if (deferred_navigation_node_ids_.erase(node.id)) {
        failed_navigation_node_ids_.insert(node.id);
        RCLCPP_ERROR(get_logger(), "NavigateToPose aborted on retry for node_id=%u", node.id);
      } else {
        deferred_navigation_node_ids_.insert(node.id);
        RCLCPP_WARN(get_logger(), "Deferring aborted waypoint node_id=%u for one retry", node.id);
      }
      continue_navigation_workflow();
      return;
    case rclcpp_action::ResultCode::CANCELED:
      RCLCPP_ERROR(get_logger(), "NavigateToPose canceled for node_id=%u", node.id);
      break;
    default:
      RCLCPP_ERROR(get_logger(), "NavigateToPose returned unknown result for node_id=%u", node.id);
      break;
  }

  mark_navigation_complete(false, "NavigateToPose did not complete successfully.");
}

void WebsocketOrchestrationNode::request_rfid_scan_at_node(const StoredWaypointNode & node)
{
  if (!rfid_scan_client_->service_is_ready()) {
    RCLCPP_WARN(
      get_logger(),
      "RFID scan service /rfid_scanner/scan_request is not available at node_id=%u; continuing",
      node.id);
    continue_navigation_workflow();
    return;
  }

  auto request = std::make_shared<RFIDScan::Request>();

  RCLCPP_INFO(get_logger(), "Requesting RFID scan at waypoint node_id=%u", node.id);
  rfid_scan_client_->async_send_request(
    request,
    [this, node](rclcpp::Client<RFIDScan>::SharedFuture future) {
      handle_rfid_scan_response(node, future);
    });
}

void WebsocketOrchestrationNode::handle_rfid_scan_response(
  const StoredWaypointNode & node,
  rclcpp::Client<RFIDScan>::SharedFuture future)
{
  const auto response = future.get();
  ++rfid_scan_count_;
  RCLCPP_INFO(
    get_logger(),
    "RFID scan complete at waypoint node_id=%u: observed %zu tags",
    node.id,
    response->response.scan.size());
  gazebo_rfid_plugin::msg::WaypointRFIDScan scan;
  scan.waypoint_node_id = node.id;
  scan.response = response->response;
  scan.response.header.stamp = scan.response.time;
  rfid_scan_publisher_->publish(scan);
  broadcast_rfid_scan_observation(node, *response);

  for (const auto & tag : response->response.scan) {
    rfid_scan_observations_.push_back(
      RFIDTagObservation{
        node.id,
        tag.uid,
        tag.data,
        tag.rssi});

    RCLCPP_INFO(
      get_logger(),
      "RFID observation: node_id=%u uid=%s data=%s rssi=%.3f",
      node.id,
      tag.uid.c_str(),
      tag.data.c_str(),
      tag.rssi);
  }

  continue_navigation_workflow();
}

void WebsocketOrchestrationNode::log_rfid_scan_summary() const
{
  struct TagSummary
  {
    std::string uid;
    std::string data;
    std::size_t observation_count;
  };

  std::unordered_map<std::string, TagSummary> tags_by_uid_and_data;
  for (const auto & observation : rfid_scan_observations_) {
    const std::string key = observation.uid + '\n' + observation.data;
    auto [it, inserted] = tags_by_uid_and_data.emplace(
      key,
      TagSummary{observation.uid, observation.data, 0});
    (void)inserted;
    ++it->second.observation_count;
  }

  RCLCPP_INFO(
    get_logger(),
    "RFID scan summary: %zu observations, %zu unique uid/data pairs",
    rfid_scan_observations_.size(),
    tags_by_uid_and_data.size());

  for (const auto & [key, tag] : tags_by_uid_and_data) {
    (void)key;
    RCLCPP_INFO(
      get_logger(),
      "RFID tag summary: uid=%s data=%s observed_count=%zu",
      tag.uid.c_str(),
      tag.data.c_str(),
      tag.observation_count);
  }
}

bool WebsocketOrchestrationNode::lookup_robot_transform_in_map(
  geometry_msgs::msg::TransformStamped & transform) const
{
  try {
    transform = tf_buffer_.lookupTransform("map", "robot_base", tf2::TimePointZero);
    return true;
  } catch (const tf2::TransformException & ex) {
    RCLCPP_WARN(
      get_logger(), "Failed to lookup transform from map to robot_base: %s", ex.what());
    return false;
  }
}

const StoredWaypointNode * WebsocketOrchestrationNode::find_closest_node(
  double world_x, double world_y) const
{
  const StoredWaypointNode * closest_node = nullptr;
  double closest_distance = 0.0;

  for (const auto & [node_id, node] : stored_waypoint_graph_.nodes_by_id) {
    (void)node_id;
    const double dx = node.world_x - world_x;
    const double dy = node.world_y - world_y;
    const double distance = std::hypot(dx, dy);

    if (closest_node == nullptr || distance < closest_distance) {
      closest_node = &node;
      closest_distance = distance;
    }

    RCLCPP_INFO(
      get_logger(),
      "Node id=%u world_x=%.3f world_y=%.3f distance=%.3lf",
      node.id,
      node.world_x,
      node.world_y,
      distance);
  }

  return closest_node;
}

const StoredWaypointNode * WebsocketOrchestrationNode::find_next_navigation_node() const
{
  const StoredWaypointNode * closest_node = nullptr;
  std::pair<bool, double> best_priority;

  for (const auto & [node_id, node] : stored_waypoint_graph_.nodes_by_id) {
    if (visited_navigation_node_ids_.count(node_id) || failed_navigation_node_ids_.count(node_id)) {
      continue;
    }

    const double dx = node.world_x - navigation_current_world_x_;
    const double dy = node.world_y - navigation_current_world_y_;
    // Prefer untried waypoints first, then compare distances within each group.
    const bool deferred = deferred_navigation_node_ids_.count(node_id) != 0;
    const auto priority = std::make_pair(deferred, std::hypot(dx, dy));

    if (closest_node == nullptr || priority < best_priority) {
      closest_node = &node;
      best_priority = priority;
    }
  }

  return closest_node;
}

}
