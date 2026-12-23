from agent.desktop import pointer_program

def test_command_modifier_uses_separate_argument():
    assert pointer_program("desktop.key", {"key": "command+a"}) == 'app.pressKey("a", ["command"])'
