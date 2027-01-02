# Temporary SceneTree driver. Project files and launch settings stay untouched.
extends SceneTree

var out_dir := OS.get_cmdline_user_args()[0]
var performed: Array[String] = []
var requested: Array[String] = []
var failed: Array[String] = []
var observations: Array[Dictionary] = []


func _initialize() -> void:
    capture.call_deferred()


func finish(error := "") -> void:
    var result := {
        "error": error, "requested_actions": requested, "failed_actions": failed,
        "observations": observations, "interaction_performed": ", ".join(performed)
    }
    var file := FileAccess.open(out_dir.path_join("result.json"), FileAccess.WRITE)
    file.store_string(JSON.stringify(result))
    file.close()
    quit(0)


func screenshot(filename: String) -> bool:
    # A minimized or idle window may never schedule another frame. Render without presenting.
    RenderingServer.force_draw(false)
    var image := root.get_texture().get_image()
    return image != null and not image.is_empty() and image.save_png(out_dir.path_join(filename)) == OK


func click_button(target: String) -> String:
    var matches: Array[BaseButton] = []
    for node in root.find_children("*", "BaseButton", true, false):
        if node.name == target or (node is Button and node.text == target):
            matches.append(node)
    if matches.is_empty():
        return "未找到按钮"
    if matches.size() != 1:
        return "同名按钮不唯一"
    var button := matches[0]
    if not button.is_visible_in_tree():
        return "按钮不可见"
    if button.disabled:
        return "按钮被禁用"
    var center := button.get_global_transform_with_canvas() * (button.size / 2.0)
    var motion := InputEventMouseMotion.new()
    motion.position = center
    root.push_input(motion, true)
    if root.gui_get_hovered_control() != button:
        return "按钮中心被遮挡或超出可点击范围"
    for down in [true, false]:
        var event := InputEventMouseButton.new()
        event.position = center
        event.button_index = MOUSE_BUTTON_LEFT
        event.pressed = down
        root.push_input(event, true)
    return ""


func press_key(target: String) -> String:
    var code := OS.find_keycode_from_string(target.trim_prefix("Arrow"))
    if code == KEY_NONE or code == KEY_UNKNOWN:
        return "无法识别按键"
    for down in [true, false]:
        var event := InputEventKey.new()
        event.keycode = code
        event.physical_keycode = code
        event.pressed = down
        Input.parse_input_event(event)
        await physics_frame
    return ""


func marker_visible(marker: String) -> bool:
    if marker.is_empty():
        return false
    for node in root.find_children("*", "CanvasItem", true, false):
        if not node.is_visible_in_tree():
            continue
        if node is Control and not node.get_global_rect().intersects(root.get_visible_rect()):
            continue
        if str(node.name) == marker or ((node is Label or node is Button) and node.text == marker):
            return true
    return false


func capture() -> void:
    var scene := str(ProjectSettings.get_setting("application/run/main_scene", ""))
    if scene.is_empty():
        finish("Godot 未配置 run/main_scene")
        return
    if not ResourceLoader.exists(scene) or change_scene_to_file(scene) != OK:
        push_error("Godot 的 run/main_scene 指向的主场景不存在或无法加载")
        finish("Godot 主场景无法加载")
        return
    await scene_changed
    await create_timer(0.7, true, false, true).timeout
    if not screenshot("initial.png"):
        finish("Godot 未能渲染首屏")
        return
    var actions = JSON.parse_string(FileAccess.get_file_as_string(out_dir.path_join("actions.json")))
    for index in range(actions.size()):
        var step = actions[index]
        var expected := str(step.get("expect", ""))
        var already: bool = step.kind != "wait" and marker_visible(expected)
        var target := str(step.get("target", "")).strip_edges()
        var wait_ms := int(step.get("wait_ms", 600))
        var label := str(step.kind) + ":" + (str(wait_ms) + "ms" if step.kind == "wait" else target)
        requested.append(label)
        var reason := ""
        if step.kind == "reload":
            finish("Godot 驱动不支持浏览器刷新，未覆盖本步")
            return
        elif step.kind != "wait" and target.is_empty():
            reason = "缺少交互目标"
        elif step.kind == "click":
            reason = click_button(target)
        elif step.kind == "key":
            reason = await press_key(target)
        if reason.is_empty():
            performed.append(label)
        else:
            failed.append(label + "（" + reason + "）")
        if wait_ms > 0:
            await create_timer(wait_ms / 1000.0, true, false, true).timeout
        var reached := reason.is_empty() and not already and marker_visible(expected)
        if not reached and not already and reason.is_empty() and not expected.is_empty():
            await create_timer(0.9, true, false, true).timeout
            reached = marker_visible(expected)
        var frame := ""
        if index == actions.size() - 1 or not reason.is_empty():
            frame = "active"
        elif index == actions.size() - 2 and (index > 0 or step.kind != "wait"):
            frame = "middle"
            if not screenshot("middle.png"):
                finish("Godot 未能渲染中间状态")
                return
        observations.append({"action": label, "expect": expected, "reached": reached,
            "actual": "节点可见" if reached else "未确认 · " + reason, "frame": frame})
        if not reason.is_empty():
            break
    if not screenshot("active.png"):
        finish("Godot 未能渲染交互画面")
        return
    finish()
