extends SceneTree
## Puts a built cave into a sample ground of our own (res://caves/<name>/sample_ground.obj, not the game's), cuts the
## ground and its collision by the sidecar's outline (CaveGroundCut), lets a capsule with a torch walk in from
## outside, and saves shots (windowed run, a renderer is needed):
##   godot --rendering-driver opengl3 --path <project> --script res://cave_check.gd -- <name> <shots dir>
## Prints «WALK {json}»: reached the deepest waypoint?, the way walked, the lowest y, fell through the ground?

const Cut = preload("res://cave_ground_cut.gd")
const Walker = preload("res://cave_walker.gd")

var side: Dictionary
var cam: Camera3D
var walker: CharacterBody3D
var out_dir := ""
var torch: OmniLight3D


func _v3(a: Array) -> Vector3:
	return Vector3(a[0], a[1], a[2])


func _wait(sec: float) -> void:
	var t0 := Time.get_ticks_msec()
	while Time.get_ticks_msec() - t0 < sec * 1000.0:
		await process_frame


func _obj(path: String) -> ArrayMesh:
	var st := SurfaceTool.new()
	st.begin(Mesh.PRIMITIVE_TRIANGLES)
	var vs: Array[Vector3] = []
	for line in FileAccess.get_file_as_string(path).split("\n"):
		if line.begins_with("v "):
			var p := line.split(" ")
			vs.append(Vector3(float(p[1]), float(p[2]), float(p[3])))
		elif line.begins_with("f "):
			var p := line.split(" ")
			for k in [1, 3, 2]:   # (Godot's front faces wind clockwise)
				var v: Vector3 = vs[int(p[k]) - 1]
				st.set_uv(Vector2(v.x, v.z) * 0.25)
				st.add_vertex(v)
	st.index()
	st.generate_normals()
	return st.commit()


func _ground_material(forest: bool) -> StandardMaterial3D:
	var m := StandardMaterial3D.new()
	var tex := NoiseTexture2D.new()
	tex.seamless = true
	tex.width = 512
	tex.height = 512
	var nz := FastNoiseLite.new()
	nz.frequency = 0.03
	tex.noise = nz
	var g := Gradient.new()
	if forest:
		g.colors = PackedColorArray([Color(0.16, 0.13, 0.08), Color(0.27, 0.24, 0.12), Color(0.22, 0.3, 0.12)])
	else:
		g.colors = PackedColorArray([Color(0.2, 0.26, 0.11), Color(0.32, 0.36, 0.16), Color(0.36, 0.33, 0.24)])
	g.offsets = PackedFloat32Array([0.0, 0.55, 1.0])
	tex.color_ramp = g
	m.albedo_texture = tex
	m.roughness = 0.95
	m.uv1_triplanar = true
	m.uv1_world_triplanar = true
	m.uv1_scale = Vector3(0.12, 0.12, 0.12)
	return m


func _trees(parent: Node3D, ground: ArrayMesh, avoid: Vector3, count: int) -> void:
	var rng := RandomNumberGenerator.new()
	rng.seed = 9
	var faces := ground.get_faces()
	var bark := StandardMaterial3D.new()
	bark.albedo_color = Color(0.22, 0.16, 0.11)
	var leaf := StandardMaterial3D.new()
	leaf.albedo_color = Color(0.13, 0.24, 0.09)
	var n := 0
	var tries := 0
	while n < count and tries < 4000:
		tries += 1
		var t := rng.randi_range(0, faces.size() / 3 - 1)
		var p := faces[t * 3]
		if Vector2(p.x - avoid.x, p.z - avoid.z).length() < 7.0:
			continue
		var trunk := MeshInstance3D.new()
		var cm := CylinderMesh.new()
		cm.top_radius = 0.18
		cm.bottom_radius = 0.28
		cm.height = 7.0
		cm.material = bark
		trunk.mesh = cm
		trunk.position = p + Vector3.UP * 3.3
		parent.add_child(trunk)
		var crown := MeshInstance3D.new()
		var sm := SphereMesh.new()
		sm.radius = rng.randf_range(1.8, 2.6)
		sm.height = sm.radius * 2.6
		sm.material = leaf
		crown.mesh = sm
		crown.position = p + Vector3.UP * rng.randf_range(7.0, 8.5)
		parent.add_child(crown)
		n += 1


func _shot(name: String) -> void:
	await _wait(0.35)
	RenderingServer.force_draw(false)   # (a covered or minimised window stops drawing: the shot would be an old frame)
	get_root().get_texture().get_image().save_png(out_dir.path_join(name + ".png"))
	print("SHOT ", name)


func _initialize() -> void:
	var args := OS.get_cmdline_user_args()
	var name: String = args[0]
	out_dir = args[1]
	DirAccess.make_dir_recursive_absolute(out_dir)
	var dir := "res://caves/%s/" % name
	side = JSON.parse_string(FileAccess.get_file_as_string(dir + name + ".cave.json"))
	var root := get_root()
	root.size = Vector2i(1280, 720)
	await process_frame
	var world := Node3D.new()
	root.add_child(world)
	await process_frame
	var env := WorldEnvironment.new()
	var e := Environment.new()
	e.background_mode = Environment.BG_SKY
	var sky := Sky.new()
	sky.sky_material = ProceduralSkyMaterial.new()
	e.sky = sky
	e.ambient_light_source = Environment.AMBIENT_SOURCE_SKY
	e.reflected_light_source = Environment.REFLECTION_SOURCE_SKY
	e.tonemap_mode = Environment.TONE_MAPPER_FILMIC
	e.fog_enabled = false
	e.glow_enabled = true   # (the glowing moss and mushrooms bloom a little, as in a game with glow on)
	e.glow_intensity = 0.6
	env.environment = e
	world.add_child(env)
	var sun := DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-48, 35, 0)
	sun.shadow_enabled = true
	sun.directional_shadow_max_distance = 90.0
	sun.light_energy = 1.3
	world.add_child(sun)

	var E := _v3(side.entrance.point)
	var nrm := _v3(side.entrance.normal)
	var facing := _v3(side.entrance.facing)
	var forest: bool = side.entrance.kind == "sinkhole"
	var cave: Node3D = (load(dir + name + ".tscn") as PackedScene).instantiate()
	world.add_child(cave)
	if "noprobes" in args:   # (diagnostics: without the dark probes / without the cave's shadows)
		cave.get_node("Dark").visible = false
	if "noshadow" in args:
		for mi in cave.get_node("Rock").get_children():
			(mi as GeometryInstance3D).cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	# the sample ground, cut by the outline; its collision from the cut faces
	var gmesh := _obj(dir + "sample_ground.obj")
	var before := gmesh.get_faces().size() / 3
	# a heightmap ground comes already holed by whole cells (cave.py did what the game's heightmap would do)
	var hm: bool = side.get("ground", "mesh") == "heightmap"
	var cut: Dictionary = {"mesh": gmesh, "removed": 0} if hm else Cut.cut_mesh(gmesh, Transform3D(), side, cave.global_transform)
	var ground := MeshInstance3D.new()
	ground.mesh = cut.mesh
	ground.material_override = _ground_material(forest)
	world.add_child(ground)
	var body := StaticBody3D.new()
	var shape := CollisionShape3D.new()
	var cps := ConcavePolygonShape3D.new()
	cps.set_faces(gmesh.get_faces() if hm else Cut.cut_faces(gmesh.get_faces(), Transform3D(), side, cave.global_transform))
	shape.shape = cps
	body.add_child(shape)
	world.add_child(body)
	print("GROUND_CUT %d of %d triangles" % [cut.removed, before])
	_trees(world, gmesh, E, 26 if forest else 10)

	# the walker: from 7 m outside the mouth, in along the tunnel that starts there, to its far end (or a chamber)
	var way: Array[Vector3] = []
	var best_t = null
	var best_d := 1e9
	var rev := false
	for t in side.plan.tunnels:
		for end in [0, t.points.size() - 1]:
			var d := _v3(t.points[end]).distance_to(E)
			if d < best_d:
				best_d = d
				best_t = t
				rev = end != 0
	var pts: Array = best_t.points.duplicate()
	if rev:
		pts.reverse()
	var out_h := Vector3(facing.x, 0, facing.z).normalized()
	way.append(E + out_h * 1.5 + Vector3.UP * 0.2)
	if side.has("way") and side.way.size() > 1:   # the way cave.py found: down through every floor to the deepest place
		for q in side.way:
			way.append(_v3(q))
	else:
		for q in pts:
			way.append(_v3(q))
		var last := way[way.size() - 1]
		for c in side.plan.chambers:
			if _v3(c.center).distance_to(last) < float(c.radius) + 4.0:
				way.append(_v3(c.center))
				break
	var start := E + out_h * 8.0 + Vector3.UP * 1.2
	walker = Walker.new()
	walker.way = way
	world.add_child(walker)
	walker.global_position = start
	torch = OmniLight3D.new()
	torch.light_color = Color(1.0, 0.68, 0.38)
	torch.light_energy = 1.8
	torch.omni_range = 10.0
	torch.shadow_enabled = true
	torch.position = Vector3(0.35, 1.55, -0.3)
	walker.add_child(torch)

	cam = Camera3D.new()
	cam.fov = 70
	cam.far = 400
	root.add_child(cam)
	cam.current = true
	await _wait(1.0)
	# outside views (the walker stands outside)
	var look := E + Vector3.UP * 1.2
	if forest:
		cam.look_at_from_position(E + out_h * 9.0 + Vector3.UP * 6.5, E - out_h * 2.0)
	else:
		cam.look_at_from_position(E + out_h * 13.0 + Vector3.UP * 3.0 + out_h.cross(Vector3.UP) * 4.0, look)
	await _shot("1_outside")
	cam.look_at_from_position(E + out_h * 5.0 + Vector3.UP * (3.2 if forest else 1.7), E - out_h * 1.5 + Vector3.UP * (0.0 if forest else 1.0))
	await _shot("2_mouth")
	# walk in; a third-person camera follows; shots on the way
	walker.go = true
	var t0 := Time.get_ticks_msec()
	var took_in := false
	while not walker.done and Time.get_ticks_msec() - t0 < 240000:
		_follow()
		await process_frame
		if not took_in and walker.index >= 3:
			took_in = true
			await _shot("3_going_in")
	_follow()
	await _shot("4_deep_with_torch")
	# from inside, looking back at the daylight in the mouth
	var back := way[min(3, way.size() - 1)] + Vector3.UP * 1.6
	cam.look_at_from_position(back, E + Vector3.UP * 1.3)
	walker.visible = true
	await _shot("5_looking_out")
	# the seam: close, at a grazing angle
	var side_dir := out_h.cross(Vector3.UP).normalized()
	cam.look_at_from_position(E + out_h * 2.2 + side_dir * 3.2 + Vector3.UP * (1.6 if forest else 2.4), E + side_dir * 1.0 + Vector3.UP * (0.0 if forest else 0.8))
	await _shot("6_seam")
	# a furnished hall (the one with a chasm first, else the biggest furnished): from a corner, high, at its middle
	var best_h = null
	for h in side.plan.get("halls", []):
		var fu: Dictionary = h.get("furnish", {})
		if not (fu.get("fronts", 0) or fu.get("houses", 0) or fu.get("gallery", false) or fu.get("chasm", false)):
			continue
		if best_h == null or (fu.get("chasm", false) and not best_h.furnish.get("chasm", false)) or 				(fu.get("chasm", false) == best_h.furnish.get("chasm", false) and float(h.size[0]) * float(h.size[1]) > float(best_h.size[0]) * float(best_h.size[1])):
			best_h = h
	if side.get("bridges", []).size() > 0:   # the bridge over the chasm, seen from its near end
		var ba := _v3(side.bridges[0].a)
		var bb := _v3(side.bridges[0].b)
		var dirb := (bb - ba).normalized()
		walker.visible = false
		cam.look_at_from_position(ba - dirb * 3.0 + Vector3.UP * 2.6, bb + Vector3.UP * 0.4)
		await _shot("9_hall")
	elif best_h != null:
		var C := _v3(best_h.center)
		var a := deg_to_rad(float(best_h.get("yaw", 0)))
		var ax := Vector3(cos(a), 0, sin(a))
		var az := Vector3(-sin(a), 0, cos(a))
		var hw := float(best_h.size[0]) * 0.5
		var hd := float(best_h.size[1]) * 0.5
		var eye := C + ax * hw * 0.8 + az * hd * 0.7 + Vector3.UP * minf(float(best_h.height) - 1.0, 5.0)
		walker.visible = false
		cam.look_at_from_position(eye, C + Vector3.UP * 0.8 - ax * hw * 0.3)
		await _shot("9_hall")
	# the dressing: the lair with the torch, then a glowing clump with no torch at all
	var dr = side.get("dressing")
	if dr is Dictionary and dr.get("lair") is Dictionary:
		var L := _v3(dr.lair.pos)
		var f := _v3(dr.lair.facing)
		walker.visible = false
		torch.reparent(world)
		torch.global_position = L + f * 2.2 + Vector3.UP * 1.6
		cam.look_at_from_position(L + f * 3.2 + Vector3.UP * 1.7, L + Vector3.UP * 0.1)
		await _shot("7_lair")
	if dr is Dictionary and dr.get("glow", []).size() > 0:
		var g = dr.glow[0]
		for gg in dr.glow:
			if gg.kind == "mushrooms":
				g = gg
				break
		torch.visible = false
		walker.visible = false
		var at := _v3(g.pos)
		var eye := at + Vector3.UP * 0.6
		var best := Vector3.ZERO
		var space := walker.get_world_3d().direct_space_state
		for k in 12:   # the freest way out from the clump (not into the rock behind it)
			var d := Vector3(cos(k * TAU / 12.0), 0.15, sin(k * TAU / 12.0)).normalized()
			var hit := space.intersect_ray(PhysicsRayQueryParameters3D.create(eye, eye + d * 3.0))
			var free: float = 3.0 if hit.is_empty() else eye.distance_to(hit.position)
			if free > best.length():
				best = d * free
		cam.look_at_from_position(eye + best.normalized() * maxf(best.length() - 0.4, 0.8), at)
		await _shot("8_glow_no_torch")
	var res := {"inside": walker.reached, "dist": walker.walked, "min_y": walker.min_y, "fell": walker.min_y < float(side.aabb[0][1]) - 2.0,
		"stuck": walker.stuck, "blocker": walker.blocker, "index": walker.index, "waypoints": way.size(), "ground_cut": cut.removed}
	print("WALK ", JSON.stringify(res))
	quit()


func _follow() -> void:
	var fwd: Vector3 = walker.heading
	var head := walker.global_position + Vector3.UP * 1.5
	var want: Vector3 = head - fwd * 3.0 + Vector3.UP * 0.7
	var q := PhysicsRayQueryParameters3D.create(head, want)
	q.exclude = [walker.get_rid()]
	var hit := walker.get_world_3d().direct_space_state.intersect_ray(q)
	if hit:
		want = head + (hit.position - head) * 0.85
	cam.look_at_from_position(want, head + fwd * 2.0 - Vector3.UP * 0.2)
