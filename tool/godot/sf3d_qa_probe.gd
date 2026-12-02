extends SceneTree
# One flat ID frame of the fitting room for the outfit QA: body cyan, pieces red (one green), background magenta.
# godot --path <wardrobe project> --resolution 1000x800 --audio-driver Dummy --script res://sf3d_qa_probe.gd -- \
#       <out.png> <clip> <frame> <yaw deg> <dist ratio> [outer item]
func _initialize():
	call_deferred("run")

func flat(c: Color) -> StandardMaterial3D:
	var m := StandardMaterial3D.new()
	m.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	m.albedo_color = c
	return m

func run():
	var a := OS.get_cmdline_user_args()
	var out: String = a[0]
	var label: String = a[1]
	var frame := int(a[2])
	var yaw := float(a[3])
	var ratio := float(a[4])
	var outer: String = a[5] if a.size() > 5 else ""
	var room = load("res://wardrobe.tscn").instantiate()
	root.add_child(room)
	for ui in room.get_children():
		if ui is CanvasLayer:
			ui.visible = false
	await process_frame
	await process_frame
	var sk: Skeleton3D = room.Equip.skeleton_of(room._model)
	var player: AnimationPlayer = room._player
	player.callback_mode_process = AnimationMixer.ANIMATION_CALLBACK_MODE_PROCESS_MANUAL
	var clip := ""
	for c in player.get_animation_list():
		if str(c).get_file() == label:
			clip = c
			break
	assert(clip != "", "no clip " + label)
	player.play(clip)
	player.seek(frame / 30.0, true)
	sk.force_update_all_bone_transforms()
	var target: Vector3 = room._bone_world(sk, "Spine1")
	room._target = target
	room._dist = room._h * ratio
	room._pitch = 0.04
	room._yaw = deg_to_rad(yaw)
	room._place_camera()
	var envs = room.find_children("*", "WorldEnvironment", true, false)
	if envs.size() > 0:
		envs[0].environment.background_color = Color(1, 0, 1)
	for n in room.get_children():
		if n is MeshInstance3D and n.mesh is PlaneMesh:
			n.material_override = flat(Color(1, 0, 1))
	for n in room._model.find_children("*", "MeshInstance3D", true, false):
		var mi := n as MeshInstance3D
		if not mi.has_meta("sf3d_piece"):
			mi.material_override = flat(Color(0, 1, 1))
	for key in room._worn:
		for mi in room._worn[key]:
			mi.material_override = flat(Color(0, 1, 0) if String(key) == outer else Color(1, 0, 0))
	await RenderingServer.frame_post_draw
	await RenderingServer.frame_post_draw
	var err := root.get_texture().get_image().save_png(out)
	assert(err == OK)
	print("QA_PROBE ", out)
	quit()
