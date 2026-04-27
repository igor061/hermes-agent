import sys
from argparse import Namespace


def test_cmd_restart_delegates_to_gateway_restart(monkeypatch):
    import hermes_cli.main as main_mod

    captured = {}

    def fake_gateway_command(args):
        captured["gateway_command"] = args.gateway_command
        captured["system"] = args.system

    monkeypatch.setattr("hermes_cli.gateway.gateway_command", fake_gateway_command)

    main_mod.cmd_restart(Namespace(system=True))

    assert captured == {
        "gateway_command": "restart",
        "system": True,
    }


def test_top_level_restart_command_routes_to_cmd_restart(monkeypatch):
    import hermes_cli.main as main_mod

    captured = {}

    def fake_cmd_restart(args):
        captured["command"] = args.command
        captured["system"] = args.system

    monkeypatch.setattr(main_mod, "cmd_restart", fake_cmd_restart)
    monkeypatch.setattr(
        sys,
        "argv",
        ["hermes", "restart", "--system"],
    )

    main_mod.main()

    assert captured == {
        "command": "restart",
        "system": True,
    }


def test_top_level_reboot_alias_routes_to_cmd_restart(monkeypatch):
    import hermes_cli.main as main_mod

    captured = {}

    def fake_cmd_restart(args):
        captured["command"] = args.command
        captured["system"] = args.system

    monkeypatch.setattr(main_mod, "cmd_restart", fake_cmd_restart)
    monkeypatch.setattr(
        sys,
        "argv",
        ["hermes", "reboot"],
    )

    main_mod.main()

    assert captured == {
        "command": "reboot",
        "system": False,
    }
