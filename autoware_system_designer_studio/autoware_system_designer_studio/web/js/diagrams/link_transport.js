// Link transport: which links of a mode ran on agnocast by a system
// measurement, looked up by the topic and the nodes at the ends of a drawn
// link. A link a module boundary cuts stands for the measured links of its
// topic on the side the boundary hides.
(function () {
  const SD = window.SD;

  // Topic -> its measured links { publisher, subscriber, transport }.
  function byTopic(records) {
    const topics = new Map();
    records.forEach((record) => {
      if (!topics.has(record.topic)) topics.set(record.topic, []);
      topics.get(record.topic).push(record);
    });
    return topics;
  }

  // Whether a measurement holds a link with an end on agnocast.
  function hasAgnocast(records) {
    return records.some(({ transport }) => transport !== "ros");
  }

  // Transports of the links on `topic` in name order, from the node path
  // `publisher` and to `subscriber` where given.
  function between(topics, topic, publisher, subscriber) {
    const found = (topics.get(topic) || []).filter(
      (link) =>
        (!publisher || link.publisher === publisher) &&
        (!subscriber || link.subscriber === subscriber),
    );
    return [...new Set(found.map(({ transport }) => transport))].sort();
  }

  // Share of agnocast in the transports of a link: "full", "partial" when it
  // is bridged or stands for links on another transport too, else null.
  function share(transports) {
    if (transports.every((transport) => transport === "ros")) return null;
    return transports.length === 1 && transports[0] === "agnocast"
      ? "full"
      : "partial";
  }

  SD.linkTransport = { byTopic, hasAgnocast, between, share };
})();
