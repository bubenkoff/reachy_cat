"""The serial laser finds its board again after it is lost (unplugged, cable swapped)."""

from reachy_cat import laser


class FakePort:
    def __init__(self, name):
        self.name, self.lines, self.broken, self.is_open = name, [], False, True

    def write(self, data):
        if self.broken:
            raise OSError(5, "Input/output error")
        self.lines.append(data.decode().strip())

    def close(self):
        self.is_open = False


def test_reconnects_to_the_board_under_its_new_name(monkeypatch):
    ports = {}

    def fake_open(port):
        if port not in ports:
            ports[port] = FakePort(port)
        return ports[port]

    monkeypatch.setattr(laser.SerialLaser, "_open", staticmethod(fake_open))
    monkeypatch.setattr(laser, "RECONNECT_S", 0.0)
    found = {"port": "/dev/ttyACM0"}
    monkeypatch.setattr(laser, "find_laser_port", lambda: found["port"])

    las = laser.SerialLaser("/dev/ttyACM0", find_again=True)
    las.set(True, 0.2)
    assert ports["/dev/ttyACM0"].lines[-1] == "L 200"

    ports["/dev/ttyACM0"].broken = True  # cable pulled
    found["port"] = None
    las.set(True, 0.3)
    assert not las.connected

    found["port"] = "/dev/ttyACM1"  # plugged back: a new name
    las.set(True, 0.25)
    assert las.connected and las.port == "/dev/ttyACM1"
    assert ports["/dev/ttyACM1"].lines[-1] == "L 250"
    las.close()
    assert ports["/dev/ttyACM1"].lines[-1] == "L 0"


def test_a_fixed_port_is_reopened_by_its_name(monkeypatch):
    opened = []

    def fake_open(port):
        opened.append(FakePort(port))
        return opened[-1]

    monkeypatch.setattr(laser.SerialLaser, "_open", staticmethod(fake_open))
    monkeypatch.setattr(laser, "RECONNECT_S", 0.0)
    monkeypatch.setattr(laser, "find_laser_port", lambda: "/dev/somewhere-else")
    las = laser.SerialLaser("/dev/ttyUSB3")
    opened[0].broken = True
    las.set(True, 0.2)
    las.set(True, 0.21)
    assert las.connected and [p.name for p in opened] == ["/dev/ttyUSB3", "/dev/ttyUSB3"]
    las.close()
