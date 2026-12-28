"""Independent C# forward simulator for search and model-based ML.

Reset from an original-engine oracle snapshot. Steps accept semantic command
dictionaries, not native byte arrays. Policies must supply legal commands.
Checkpoints contain full information, including fog and deferred action queues.
"""
from .client import Worker


class ForwardWorker(Worker):
    def __init__(self, dll=None):
        super().__init__(dll=dll, backend="forward-serve")

    def reset(self, snapshot, env=0):
        return self.request(op="reset", snapshot=snapshot, env=env)

    def step(self, command, env=0):
        return self.request(op="step", command=command, env=env)

    def save(self, env=0):
        return self.request(op="save", env=env)["state"]

    def load(self, checkpoint, env=0):
        return self.request(op="load", state=checkpoint, env=env)

    def clone(self, destination, env=0):
        return self.request(op="clone", to=destination, env=env)

    def observe(self, env=0):
        return self.request(op="observe", env=env)
