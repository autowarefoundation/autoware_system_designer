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
#include <random>
#include <set>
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

inline void fill(std_msgs::msg::Header & message, const std::string & label, const uint64_t, const rclcpp::Time & start, int)
{
  message.stamp = start;
  message.frame_id = label;
}

inline void fill(std_msgs::msg::ColorRGBA & message, const std::string &, const uint64_t count, const rclcpp::Time &, int)
{
  message.r = count % 3 == 0 ? 1.0f : 0.0f;
  message.g = count % 3 == 1 ? 1.0f : 0.0f;
  message.b = count % 3 == 2 ? 1.0f : 0.0f;
  message.a = 1.0f;
}

// Messages with a `data` field: text, a number, or four numbers.
template <typename MessageT>
auto fill(MessageT & message, const std::string & label, const uint64_t count, const rclcpp::Time &, int)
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
void fill(MessageT &, const std::string &, const uint64_t, const rclcpp::Time &, long)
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
/// its outputs when its trigger conditions fire, after a run of its processing time; a header carries
/// the time the run started. The node starts its timers after a random launch delay, and every timer
/// ticks at a random phase of its own.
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
    launch_delay_ = std::chrono::duration_cast<std::chrono::nanoseconds>(
      std::chrono::duration<double>(std::uniform_real_distribution<double>(0.0, 1.0)(random_)));
    RCLCPP_INFO(get_logger(), "launch delay %.1f ms", launch_delay_.count() / 1e6);
  }

protected:
  template <typename MessageT>
  void input(const std::string & name, const rclcpp::QoS & qos)
  {
    subscriptions_.push_back(
      create_subscription<MessageT>(
        "~/input/" + name, qos, [this, name](const typename MessageT::ConstSharedPtr message) {
          Port & port = inputs_[name];
          ++port.count;
          if (due(port)) {
            RCLCPP_INFO(
              get_logger(), "heard %s #%lu: %s", name.c_str(), port.count, to_yaml(*message, true).c_str());
          }
          for (Rule & rule : input_rules_[name]) {
            fire(rule);
          }
          for (const auto & join : input_joins_[name]) {
            arrive(*join, name);
          }
        }));
    inputs_[name];
  }

  template <typename MessageT>
  void output(const std::string & name, const rclcpp::QoS & qos)
  {
    auto publisher = create_publisher<MessageT>("~/output/" + name, qos);
    outputs_[name] = [this, name, publisher](const rclcpp::Time & start) {
      Port & port = output_ports_[name];
      ++port.count;
      MessageT message;
      detail::fill(message, std::string(get_name()) + " " + name, port.count, start, 0);
      publisher->publish(message);
      if (due(port)) {
        RCLCPP_INFO(get_logger(), "said %s #%lu: %s", name.c_str(), port.count, to_yaml(message, true).c_str());
      }
    };
  }

  /// Outputs published only while the boolean parameter `parameter` is true, as launched; true when
  /// it is not set.
  void switch_outputs(const std::string & parameter, const std::vector<std::string> & outputs)
  {
    bool on = true;
    get_parameter(parameter, on);
    RCLCPP_INFO(get_logger(), "debug switch %s: %s", parameter.c_str(), on ? "on" : "off");
    if (!on) {
      muted_.insert(outputs.begin(), outputs.end());
    }
  }

  /// Subscribes the topics the parameter `topics` names, a list or one name, as an observer does: by
  /// the type the parameter `type` names, or the type the graph shows once the topic is published.
  void observe(const std::string & topics, const std::string & type)
  {
    std::vector<std::string> names;
    rclcpp::Parameter parameter;
    if (get_parameter(topics, parameter)) {
      if (parameter.get_type() == rclcpp::ParameterType::PARAMETER_STRING_ARRAY) {
        names = parameter.as_string_array();
      } else if (parameter.get_type() == rclcpp::ParameterType::PARAMETER_STRING && !parameter.as_string().empty()) {
        names.push_back(parameter.as_string());
      }
    }
    std::string message_type;
    if (!type.empty() && get_parameter(type, parameter) &&
        parameter.get_type() == rclcpp::ParameterType::PARAMETER_STRING) {
      message_type = parameter.as_string();
    }
    for (const auto & name : names) {
      observed_[name] = message_type;
    }
    RCLCPP_INFO(get_logger(), "observing %zu topic(s)", names.size());
    timers_.push_back(create_wall_timer(std::chrono::seconds(1), [this]() { subscribe_observed(); }));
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

  /// Process publishing `outputs` after a run of about `latency_ms` (the design's expected latency,
  /// else 1 to 5 ms by name), and then running the processes in `triggers`.
  void process(
    const std::string & name, std::vector<std::string> outputs, std::vector<std::string> triggers,
    const double latency_ms)
  {
    const double mean_ms = latency_ms > 0.0 ? latency_ms : 1.0 + 4.0 * fraction(name);
    processes_[name] = Process{std::move(outputs), std::move(triggers), mean_ms, false};
  }

  /// Timer of a periodic rule; its first tick comes after the launch delay and a random phase within
  /// the period.
  void on_timer(const double rate_hz, Rule rule)
  {
    const auto period = std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::duration<double>(1.0 / rate_hz));
    const auto phase = std::chrono::duration_cast<std::chrono::nanoseconds>(
      period * std::uniform_real_distribution<double>(0.0, 1.0)(random_));
    RCLCPP_INFO(
      get_logger(), "timer of %s: period %.1f ms, phase %.1f ms", rule.process.c_str(), period.count() / 1e6,
      phase.count() / 1e6);
    const auto shared = std::make_shared<Rule>(std::move(rule));
    const auto index = timers_.size();
    timers_.push_back(create_wall_timer(launch_delay_ + phase, [this, shared, period, index]() {
      timers_[index]->cancel();
      timers_[index] = create_wall_timer(period, [this, shared]() { fire(*shared); });
      fire(*shared);
    }));
  }

  void on_input(const std::string & name, Rule rule) { input_rules_[name].push_back(std::move(rule)); }

  /// Join of `inputs` running `process` once every input that has delivered a message has a new one.
  void on_join(const std::string & process, const std::vector<std::string> & inputs)
  {
    const auto join = std::make_shared<Join>();
    join->process = process;
    for (const auto & name : inputs) {
      join->fresh[name] = false;
      input_joins_[name].push_back(join);
    }
  }

  void on_start(Rule rule)
  {
    rule.once = true;
    const auto shared = std::make_shared<Rule>(std::move(rule));
    timers_.push_back(
      create_wall_timer(launch_delay_ + std::chrono::milliseconds(100), [this, shared]() { fire(*shared); }));
  }

private:
  struct Port
  {
    uint64_t count{0};
    std::chrono::steady_clock::time_point logged{};
  };

  struct Join
  {
    std::string process;
    std::map<std::string, bool> fresh;
  };

  struct Process
  {
    std::vector<std::string> outputs;
    std::vector<std::string> triggers;
    double latency_ms{0.0};
    bool running{false};
  };

  /// Stable value in [0, 1) of a name within this node.
  double fraction(const std::string & name) const
  {
    const auto hash = std::hash<std::string>{}(std::string(get_fully_qualified_name()) + " " + name);
    return static_cast<double>(hash % 1000) / 1000.0;
  }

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

  void fire(Rule & rule)
  {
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

  void arrive(Join & join, const std::string & name)
  {
    join.fresh[name] = true;
    for (const auto & [input, fresh] : join.fresh) {
      if (!fresh && inputs_[input].count > 0) {
        return;
      }
    }
    for (auto & [input, fresh] : join.fresh) {
      fresh = false;
    }
    run(join.process);
  }

  void run(const std::string & name)
  {
    Process & process = processes_[name];
    if (process.running) {
      return;
    }
    process.running = true;
    const rclcpp::Time start = now();
    std::uniform_real_distribution<double> spread(0.75, 1.25);
    std::this_thread::sleep_for(std::chrono::duration<double, std::milli>(process.latency_ms * spread(random_)));
    for (const auto & output : process.outputs) {
      if (!muted_.count(output)) {
        outputs_[output](start);
      }
    }
    for (const auto & next : process.triggers) {
      run(next);
    }
    process.running = false;
  }

  /// Subscribes each observed topic whose type is known, from its parameter or from the graph.
  void subscribe_observed()
  {
    const auto graph = get_topic_names_and_types();
    for (auto & [name, type] : observed_) {
      if (subscribed_.count(name)) {
        continue;
      }
      if (type.empty()) {
        const auto found = graph.find(name);
        if (found == graph.end() || found->second.empty()) {
          continue;
        }
        type = found->second.front();
      }
      const std::string label = "observed " + name;
      subscriptions_.push_back(create_generic_subscription(
        name, type, rclcpp::QoS(10), [this, label](std::shared_ptr<rclcpp::SerializedMessage> message) {
          Port & port = inputs_[label];
          ++port.count;
          if (due(port)) {
            RCLCPP_INFO(
              get_logger(), "heard %s #%lu: %zu bytes", label.c_str(), port.count, message->size());
          }
        }));
      subscribed_.insert(name);
      RCLCPP_INFO(get_logger(), "subscribed %s [%s]", name.c_str(), type.c_str());
    }
  }

  std::map<std::string, std::string> observed_;
  std::set<std::string> subscribed_;
  std::map<std::string, Port> inputs_;
  std::map<std::string, Port> output_ports_;
  std::map<std::string, std::function<void(const rclcpp::Time &)>> outputs_;
  std::map<std::string, Process> processes_;
  std::set<std::string> muted_;
  std::map<std::string, std::vector<Rule>> input_rules_;
  std::map<std::string, std::vector<std::shared_ptr<Join>>> input_joins_;
  std::vector<rclcpp::SubscriptionBase::SharedPtr> subscriptions_;
  std::vector<rclcpp::ServiceBase::SharedPtr> services_;
  std::vector<rclcpp::TimerBase::SharedPtr> timers_;
  std::minstd_rand random_{std::random_device{}()};
  std::chrono::nanoseconds launch_delay_{0};
};

}  // namespace autoware::system_designer_demo_nodes

#endif  // AUTOWARE__SYSTEM_DESIGNER_DEMO_NODES__DUMMY_NODE_HPP_
