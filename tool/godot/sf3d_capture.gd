extends SceneTree
# Captures a dressed fitting-room scene for the clearance bake and the outfit QA.
# godot --path <wardrobe project> --resolution 1000x800 --audio-driver Dummy --script res://sf3d_capture.gd -- \
#       <out.json> <clips,comma> <items,comma>
# The format is the bench's (work/cloth_fix_lab/capture.gd): objs[] with item, name, surfaces (p, n, b, w, i),
# joints, bind; rest[] the skeleton's rest transforms; clips{label: [{t, poses}]}.

func _initialize():
	call_deferred("run")

func flat(t: Transform3D) -> Array:
	return [t.basis.x.x, t.basis.y.x, t.basis.z.x, t.origin.x,
			t.basis.x.y, t.basis.y.y, t.basis.z.y, t.origin.y,
			t.basis.x.z, t.basis.y.z, t.basis.z.z, t.origin.z]

func run():
	var args := OS.get_cmdline_user_args()
	if args.size() < 3:
		printerr("usage: out.json clips items")
		quit(2)
		return
	var out: String = args[0]
	var clips := Array(args[1].split(",")).filter(func(s): return String(s) != "")
	var items := Array(args[2].split(",")).filter(func(s): return String(s) != "")
	var room = load("res://wardrobe.tscn").instantiate()
	root.add_child(room)
	await process_frame
	await process_frame
	var player: AnimationPlayer = room._player
	var sk: Skeleton3D = room.Equip.skeleton_of(room._model)
	if player == null or sk == null:
		printerr("CAPTURE no player or skeleton")
		quit(2)
		return
	player.callback_mode_process = AnimationMixer.ANIMATION_CALLBACK_MODE_PROCESS_MANUAL
	player.stop()
	var shapes := []
	for key in items:
		if not room._worn.has(key):
			printerr("CAPTURE no worn item ", key)
			quit(2)
			return
		for mi in room._worn[key]:
			var skin: Skin = mi.skin
			var surf_list := []
			for s in mi.mesh.get_surface_count():
				var ar = mi.mesh.surface_get_arrays(s)
				var pos := []
				var normals := []
				for v in ar[Mesh.ARRAY_VERTEX]:
					pos.append([v.x, v.y, v.z])
				for v in ar[Mesh.ARRAY_NORMAL]:
					normals.append([v.x, v.y, v.z])
				var idx: PackedInt32Array = ar[Mesh.ARRAY_INDEX]
				if idx.is_empty():
					idx = PackedInt32Array(range(pos.size()))
				surf_list.append({"p": pos, "n": normals, "b": Array(ar[Mesh.ARRAY_BONES]),
								  "w": Array(ar[Mesh.ARRAY_WEIGHTS]), "i": Array(idx)})
			var joints := []
			var binds := []
			for h in skin.get_bind_count():
				var n := sk.find_bone(skin.get_bind_name(h)) if skin.get_bind_name(h) != &"" else skin.get_bind_bone(h)
				assert(n >= 0)
				joints.append(n)
				binds.append(flat(skin.get_bind_pose(h)))
			shapes.append({"item": key, "name": str(mi.name), "surfaces": surf_list, "joints": joints, "bind": binds})
	var tf := []
	for n in sk.get_bone_count():
		tf.append(flat(sk.global_transform * sk.get_bone_global_rest(n)))
	var data := {"objs": shapes, "rest": tf, "clips": {}}
	for label in clips:
		var clip := ""
		for c in player.get_animation_list():
			if str(c).get_file() == label:
				clip = c
				break
		if clip == "":
			printerr("CAPTURE missing clip ", label, " ", player.get_animation_list())
			quit(2)
			return
		var length_sec = player.get_animation(clip).length
		player.play(clip)
		var samples := []
		for f in range(int(round(length_sec * 30)) + 1):
			var t = minf(f / 30.0, maxf(0.0, length_sec - 0.00001))
			player.seek(t, true)
			sk.force_update_all_bone_transforms()
			var poses := []
			for n in sk.get_bone_count():
				poses.append(flat(sk.global_transform * sk.get_bone_global_pose(n)))
			samples.append({"t": t, "poses": poses})
		data.clips[label] = samples
		print("CLIP ", label, " ", samples.size())
	var file := FileAccess.open(out, FileAccess.WRITE)
	file.store_string(JSON.stringify(data))
	file.close()
	print("CAPTURE_OK ", out)
	quit()
