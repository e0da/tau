package schemas

// refuses: architecture._single.nats: conflicting values 2 and 1
architecture: ports: queue: {drivers: kafka: owns: ["nats"], default: "kafka"}
