// Copyright 2026 TIER IV, inc.
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//     http://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.

#ifndef AUTOWARE__SYSTEM_DESIGNER_DEMO_NODES__DUMMY_NODE_HPP_
#define AUTOWARE__SYSTEM_DESIGNER_DEMO_NODES__DUMMY_NODE_HPP_

#include <rclcpp/rclcpp.hpp>

#include <std_msgs/msg/color_rgba.hpp>
#include <std_msgs/msg/header.hpp>

#include <chrono>
#include <cstdint>
#include <functional>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <type_traits>
#include <utility>
#include <vector>

namespace autoware::system_designer_demo_nodes
{

namespace detail
{
template <typename T>
struct IsVector : std::false_type
{
};
template <typename T, typename A>
struct IsVector<std::vector<T, A>> : std::true_type
{
};

template <typename T>
T number(const uint64_t count)
{
  if constexpr (std::is_same_v<T, bool>) {
    return count % 2 == 1;
  } else if constexpr (std::is_floating_point_v<T>) {
    return static_cast<T>(count % 1000) * static_cast<T>(0.1);
  } else {
    return static_cast<T>(count % 100);
  }
}

inline void fill(std_msgs::msg::Header & message, const std::string & label, const uint64_t, rclcpp::Node & node, int)
{
  message.stamp = node.now();
  message.frame_id = label;
}

inline void fill(std_msgs::msg::ColorRGBA & message, const std::string &, const uint64_t count, rclcpp::Node &, int)
{
  message.r = count % 3 == 0 ? 1.0f : 0.0f;
  message.g = count % 3 == 1 ? 1.0f : 0.0f;
  message.b = count % 3 == 2 ? 1.0f : 0.0f;
  message.a = 1.0f;
}

// Messages with a `data` field: text, a number, or four numbers.
template <typename MessageT>
auto fill(MessageT & message, const std::string & label, const uint64_t count, rclcpp::Node &, int)
  -> decltype(message.data, void())
{
  using DataT = std::decay_t<decltype(message.data)>;
  if constexpr (std::is_same_v<DataT, std::string>) {
    message.data = label + " #" + std::to_string(count);
  } else if constexpr (IsVector<DataT>::value) {
    for (uint64_t i = 0; i < 4; ++i) {
      message.data.push_back(number<typename DataT::value_type>(count + i));
    }
  } else {
    message.data = number<DataT>(count);
  }
}

// Any other message is published default-constructed.
template <typename MessageT>
void fill(MessageT &, const std::string &, const uint64_t, rclcpp::Node &, long)
{
}
}  // namespace detail

/// Quality of service of a port; a subscriber without a design value accepts any publisher.
inline rclcpp::QoS port_qos(const std::string & reliability, const std::string & durability, const bool subscriber)
{
  rclcpp::QoS qos(10);
  if (reliability == "best_effort" || (reliability.empty() && subscriber)) {
    qos.best_effort();
  }
  if (durability == "transient_local") {
    qos.transient_local();
  }
  return qos;
}

/// Node of a dummy node design: every port carries generated messages, and each process publishes
/// its outputs when its trigger conditions fire.
///
/// The parameters `input_domain_id` and `output_domain_id` place the subscribers or the publishers in
/// another communication domain than the node's, which makes the node a bridge between the two.
class DummyNode : public rclcpp::Node
{
public:
  /// One way a process is fired; `gates` lists groups of inputs of which one each must have arrived.
  struct Rule
  {
    std::string process;
    std::vector<std::vector<std::string>> gates;
    bool once{false};
    bool fired{false};
  };

  DummyNode(const std::string & name, const rclcpp::NodeOptions & options)
  : rclcpp::Node(
      name, rclcpp::NodeOptions(options)
              .allow_undeclared_parameters(true)
              .automatically_declare_parameters_from_overrides(true))
  {
    // Parameters as launched, including the ones the E/E architecture resolves (addresses, interfaces).
    for (const auto & parameter : get_parameters(list_parameters({}, 0).names)) {
      RCLCPP_INFO(get_logger(), "parameter %s: %s", parameter.get_name().c_str(), parameter.value_to_string().c_str());
    }
    input_side_ = side("input_domain_id");
    output_side_ = side("output_domain_id");
    if (input_side_) {
      rclcpp::ExecutorOptions executor_options;
      executor_options.context = input_side_->get_node_base_interface()->get_context();
      input_executor_ = std::make_shared<rclcpp::executors::SingleThreadedExecutor>(executor_options);
      input_executor_->add_node(input_side_);
      input_thread_ = std::thread([this]() { input_executor_->spin(); });
    }
  }

  ~DummyNode() override
  {
    if (input_executor_) {
      input_executor_->cancel();
      input_thread_.join();
    }
    for (const auto & node : {input_side_, output_side_}) {
      if (node) {
        node->get_node_base_interface()->get_context()->shutdown("dummy node destroyed");
      }
    }
  }

protected:
  template <typename MessageT>
  void input(const std::string & name, const rclcpp::QoS & qos)
  {
    rclcpp::Node & node = input_side_ ? *input_side_ : *this;
    subscriptions_.push_back(
      node.create_subscription<MessageT>(
        topic("~/input/" + name), qos, [this, name](const typename MessageT::ConstSharedPtr message) {
          const std::lock_guard<std::recursive_mutex> lock(mutex_);
          Port & port = inputs_[name];
          ++port.count;
          if (due(port)) {
            RCLCPP_INFO(
              get_logger(), "heard %s #%lu: %s", name.c_str(), port.count, to_yaml(*message, true).c_str());
          }
          for (Rule & rule : input_rules_[name]) {
            fire(rule);
          }
        }));
    inputs_[name];
  }

  template <typename MessageT>
  void output(const std::string & name, const rclcpp::QoS & qos)
  {
    rclcpp::Node & node = output_side_ ? *output_side_ : *this;
    auto publisher = node.create_publisher<MessageT>(topic("~/output/" + name), qos);
    outputs_[name] = [this, name, publisher]() {
      Port & port = output_ports_[name];
      ++port.count;
      MessageT message;
      detail::fill(message, std::string(get_name()) + " " + name, port.count, *this, 0);
      publisher->publish(message);
      if (due(port)) {
        RCLCPP_INFO(get_logger(), "said %s #%lu: %s", name.c_str(), port.count, to_yaml(message, true).c_str());
      }
    };
  }

  template <typename ServiceT>
  void server(const std::string & name)
  {
    services_.push_back(
      create_service<ServiceT>(
        "~/service/" + name, [this, name](
                               const typename ServiceT::Request::SharedPtr,
                               typename ServiceT::Response::SharedPtr) {
          RCLCPP_INFO(get_logger(), "served %s", name.c_str());
        }));
  }

  /// Process publishing `outputs` and then running the processes in `triggers`.
  void process(const std::string & name, std::vector<std::string> outputs, std::vector<std::string> triggers)
  {
    processes_[name] = Process{std::move(outputs), std::move(triggers), false};
  }

  void on_timer(const double rate_hz, Rule rule)
  {
    const auto period = std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::duration<double>(1.0 / rate_hz));
    const auto shared = std::make_shared<Rule>(std::move(rule));
    timers_.push_back(create_wall_timer(period, [this, shared]() { fire(*shared); }));
  }

  void on_input(const std::string & name, Rule rule) { input_rules_[name].push_back(std::move(rule)); }

  void on_start(Rule rule)
  {
    rule.once = true;
    const auto shared = std::make_shared<Rule>(std::move(rule));
    timers_.push_back(create_wall_timer(std::chrono::milliseconds(100), [this, shared]() { fire(*shared); }));
  }

private:
  struct Port
  {
    uint64_t count{0};
    std::chrono::steady_clock::time_point logged{};
  };

  struct Process
  {
    std::vector<std::string> outputs;
    std::vector<std::string> triggers;
    bool running{false};
  };

  // One log line per port every five seconds.
  static bool due(Port & port)
  {
    const auto now = std::chrono::steady_clock::now();
    if (port.count > 1 && now - port.logged < std::chrono::seconds(5)) {
      return false;
    }
    port.logged = now;
    return true;
  }

  // Node in the communication domain the parameter `name` gives; none when the parameter is not set.
  rclcpp::Node::SharedPtr side(const std::string & name)
  {
    const int64_t domain_id = get_parameter_or<int64_t>(name, -1);
    if (domain_id < 0) {
      return nullptr;
    }
    rclcpp::InitOptions init_options;
    init_options.auto_initialize_logging(false);
    init_options.set_domain_id(static_cast<size_t>(domain_id));
    const auto context = std::make_shared<rclcpp::Context>();
    context->init(0, nullptr, init_options);
    RCLCPP_INFO(get_logger(), "%s: domain %ld", name.c_str(), domain_id);
    return std::make_shared<rclcpp::Node>(
      std::string(get_name()) + "_domain_" + std::to_string(domain_id), get_namespace(),
      rclcpp::NodeOptions().context(context).use_global_arguments(false).start_parameter_services(false));
  }

  // Name of a port topic as this node resolves and remaps it, for either side.
  std::string topic(const std::string & name) { return get_node_topics_interface()->resolve_topic_name(name); }

  void fire(Rule & rule)
  {
    const std::lock_guard<std::recursive_mutex> lock(mutex_);
    if (rule.once && rule.fired) {
      return;
    }
    for (const auto & group : rule.gates) {
      bool arrived = false;
      for (const auto & name : group) {
        arrived = arrived || inputs_[name].count > 0;
      }
      if (!arrived) {
        return;
      }
    }
    rule.fired = true;
    run(rule.process);
  }

  void run(const std::string & name)
  {
    Process & process = processes_[name];
    if (process.running) {
      return;
    }
    process.running = true;
    for (const auto & output : process.outputs) {
      outputs_[output]();
    }
    for (const auto & next : process.triggers) {
      run(next);
    }
    process.running = false;
  }

  std::map<std::string, Port> inputs_;
  std::map<std::string, Port> output_ports_;
  std::map<std::string, std::function<void()>> outputs_;
  std::map<std::string, Process> processes_;
  std::map<std::string, std::vector<Rule>> input_rules_;
  std::vector<rclcpp::SubscriptionBase::SharedPtr> subscriptions_;
  std::vector<rclcpp::ServiceBase::SharedPtr> services_;
  std::vector<rclcpp::TimerBase::SharedPtr> timers_;
  // Guards the ports and processes: the inputs of another domain arrive on their own thread.
  std::recursive_mutex mutex_;
  rclcpp::Node::SharedPtr input_side_;
  rclcpp::Node::SharedPtr output_side_;
  rclcpp::executors::SingleThreadedExecutor::SharedPtr input_executor_;
  std::thread input_thread_;
};

}  // namespace autoware::system_designer_demo_nodes

#endif  // AUTOWARE__SYSTEM_DESIGNER_DEMO_NODES__DUMMY_NODE_HPP_
