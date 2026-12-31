# Temporary SceneTree driver. Project files and launch settings stay untouched.
extends SceneTree

var out_dir := OS.get_cmdline_user_args()[0]
var performed: Array[String] = []
var requested: Array[String] = []
var failed: Array[String] = []


func _initialize() -> void:
    capture.call_deferred()


func finish(error := "") -> void:
    var result := {
        "error": error, "requested_actions": requested, "failed_actions": failed,
        "interaction_performed": ", ".join(performed)
    }
    var file := FileAccess.open(out_dir.path_join("result.json"), FileAccess.WRITE)
    file.store_string(JSON.stringify(result))
    file.close()
    quit(0)


func screenshot(filename: String) -> bool:
    await RenderingServer.frame_post_draw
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
    button.pressed.emit()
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
    if not await screenshot("initial.png"):
        finish("Godot 未能渲染首屏")
        return
    var actions = JSON.parse_string(FileAccess.get_file_as_string(out_dir.path_join("actions.json")))
    for step in actions:
        var target := str(step.get("target", "")).strip_edges()
        var wait_ms := int(step.get("wait_ms", 600))
        var label := str(step.kind) + ":" + (str(wait_ms) + "ms" if step.kind == "wait" else target)
        requested.append(label)
        var reason := ""
        if step.kind != "wait" and target.is_empty():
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
    if not await screenshot("active.png"):
        finish("Godot 未能渲染交互画面")
        return
    finish()
