from . import config
from .dispatch import Start


class Leg:
    def __init__(self, origin, stop, began, end, km):
        self.origin = origin
        self.stop = stop
        self.began = began
        self.end = end
        self.km = km


class Bus:
    def __init__(self, id, service, stop, capacity=25, ready=0.0):
        self.id = id
        self.service = service
        self.stop = stop
        self.capacity = capacity
        self.ready = ready   # when it can leave the current stop
        self.tasks = []
        self.leg = None      # the drive it is on now, if any
        self.onboard = {}    # request id -> party size
        self.boarding = []   # driver mode: riders to check in
        self.km = 0.0

    def load(self):
        return sum(self.onboard.values())

    def start(self, now):
        # when/where a new plan can start
        load = self.load() + sum(t.party for t in self.boarding)
        if self.leg:
            return Start(self.leg.stop, max(self.leg.end, now), load)
        return Start(self.stop, max(self.ready, now), load)

    def give(self, tasks, now):
        if not self.leg:
            self.ready = max(self.ready, now)
        self.tasks = tasks

    def drop(self, rid):
        self.tasks = [t for t in self.tasks if t.rid != rid]
        self.boarding = [t for t in self.boarding if t.rid != rid]

    def depart(self, when, network):
        to = self.tasks[0].stop
        self.leg = Leg(self.stop, to, when, when + network.seconds(self.stop, to), network.km(self.stop, to))

    def reach(self, when):
        self.km += self.leg.km
        self.stop, self.leg, self.ready = self.leg.stop, None, when

    def take_tasks_here(self):
        n = 0
        while n < len(self.tasks) and self.tasks[n].stop == self.stop:
            n += 1
        here, self.tasks = self.tasks[:n], self.tasks[n:]
        return here

    def advance(self, now, network, on_event):
        # for simulated buses
        while True:
            if self.leg:
                if self.leg.end > now:
                    return
                self.reach(self.leg.end)
            elif not self.tasks or self.ready > now:
                return
            elif self.tasks[0].stop != self.stop:
                self.depart(self.ready, network)
                continue
            here = self.take_tasks_here()
            for task in here:
                if task.pickup:
                    self.onboard[task.rid] = task.party
                else:
                    self.onboard.pop(task.rid, None)
                on_event(self, task, self.ready)
            if here:
                people = sum(t.party for t in here)
                self.ready += config.DWELL_SECONDS + config.BOARD_SECONDS * people
