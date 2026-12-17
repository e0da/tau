"""NATS driver of the bus server port: the `nats-server -c` file for a hub or a leaf."""

from __future__ import annotations

from tau.contracts.bus_server import ServerPlan


class NatsBusServer:
    """Each server is named for its JetStream domain; a leaf dials the hub, the hub takes leaves."""

    def config(self, plan: ServerPlan) -> str:
        leafnodes = (
            f"leafnodes {{ listen: {plan.leaf_listen} }}"
            if plan.role == "hub"
            else f'leafnodes {{ remotes = [ {{ url: "{plan.hub_url}" }} ] }}'
        )
        return (
            f'server_name: "{plan.name}"\n'
            f"listen: {plan.listen}\n"
            f'jetstream {{ store_dir: "{plan.store_dir}", domain: "{plan.name}" }}\n'
            f"{leafnodes}\n"
        )
