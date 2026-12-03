extends SceneTree
## Builds res://caves/<name>/<name>.tscn from the imported <name>.glb and its sidecar <name>.cave.json (headless):
##   godot --headless --path <project> --script res://cave_build.gd -- <name>
## The scene holds its own nodes (meshes saved as meshes/*.res, LODs from the importer kept), so nothing depends on
## the GLB's import settings:
##   Cave_<name>
##     Rock/cave_i_j ...      chunks, the rock surface (triplanar, world-aligned), shadows cast from both sides
##     Rock/cave_mouth        the rock frame round the opening
##     Scatter/...            rocks, stalactites, stalagmites (shared meshes)
##     Collision              StaticBody3D + the trimesh shape (the cave, the frame, big rocks)
##     Dark/...               ReflectionProbes (interior, dark ambient) along the tunnels and in the chambers: the
##                            sky's ambient light does not reach inside
##     Lights/LIGHT_nn        the marked light spots: OmniLight3D, warm and dim (visible = the sidecar's choice)
##     Entrance               Marker3D on the mouth's floor point, -Z along the ground's normal (out)

var DIR := ""


func _v3(a: Array) -> Vector3:
	return Vector3(a[0], a[1], a[2])


func _own(n: Node, root_node: Node) -> void:
	for ch in n.get_children():
		ch.owner = root_node
		_own(ch, root_node)


# a node's place in the GLB's scene: its own transform times its parents' (global_transform is not ready in
# _initialize, the tree is not running yet)
func _xf(n: Node, top: Node) -> Transform3D:
	var t := Transform3D()
	var x: Node = n
	while x != null and x != top.get_parent():
		if x is Node3D:
			t = (x as Node3D).transform * t
		x = x.get_parent()
	return t


func _save_mesh(m: Mesh, name: String) -> Mesh:
	var path := DIR + "meshes/" + name + ".res"
	ResourceSaver.save(m, path)
	return load(path)


var PLANE_O := Vector3.ZERO   # the ground plane at the mouth: no probe box may reach above it (it would darken the ground)
var PLANE_N := Vector3.UP


func _probe(parent: Node, name: String, centre: Vector3, along: Vector3, size: Vector3) -> void:
	var b0 := Basis()
	var f0 := Vector3(along.x, 0, along.z)
	if f0.length() > 0.01:
		b0 = Basis.looking_at(f0.normalized(), Vector3.UP)
	# how far the box reaches along the plane's normal; lowered and made shorter until it stays 0.3 m under the ground
	for i in 8:
		var reach := absf(PLANE_N.dot(b0.x)) * size.x * 0.5 + absf(PLANE_N.dot(b0.y)) * size.y * 0.5 + absf(PLANE_N.dot(b0.z)) * size.z * 0.5
		var over := (centre - PLANE_O).dot(PLANE_N) + reach + 0.3
		if over <= 0.0 or size.y <= 1.6:
			break
		var cut := minf(over, size.y - 1.6)
		size.y -= cut
		centre.y -= cut * 0.5
	if size.y <= 1.6 and (centre - PLANE_O).dot(PLANE_N) > -1.0:
		return   # (a passage right under the ground: left to the ambient light)
	var p := ReflectionProbe.new()
	p.name = name
	p.interior = true
	p.ambient_mode = ReflectionProbe.AMBIENT_COLOR
	p.ambient_color = Color(0.035, 0.035, 0.04)
	p.ambient_color_energy = 1.0
	p.update_mode = ReflectionProbe.UPDATE_ONCE
	p.blend_distance = 1.5
	p.intensity = 0.4
	p.size = size
	var b := Basis()
	var f := Vector3(along.x, 0, along.z)
	if f.length() > 0.01:
		b = Basis.looking_at(f.normalized(), Vector3.UP)
	p.transform = Transform3D(b, centre)
	parent.add_child(p)


func _initialize() -> void:
	var args := OS.get_cmdline_user_args()
	var name: String = args[0]
	DIR = "res://caves/%s/" % name
	var side = JSON.parse_string(FileAccess.get_file_as_string(DIR + name + ".cave.json"))
	DirAccess.make_dir_recursive_absolute(DIR + "meshes")
	# the surface's own material with a sharper triplanar blend: at the default (1) the three projections mix on every
	# curved wall and smear into stretched streaks
	var src: StandardMaterial3D = (load(DIR + "material/" + String(side.material) + ".tres") as StandardMaterial3D).duplicate()
	src.uv1_triplanar_sharpness = 6.0
	src.uv1_triplanar = true
	src.uv1_world_triplanar = true
	ResourceSaver.save(src, DIR + "material/cave_rock.tres")
	var mat: Material = load(DIR + "material/cave_rock.tres")
	var glb: Node = (load(DIR + name + ".glb") as PackedScene).instantiate()
	var root := Node3D.new()
	root.name = "Cave_" + name
	var rock := Node3D.new()
	rock.name = "Rock"
	root.add_child(rock)
	var scatter := Node3D.new()
	scatter.name = "Scatter"
	root.add_child(scatter)
	var dressing := Node3D.new()
	dressing.name = "Dressing"
	root.add_child(dressing)
	var saved := {}
	var tris := 0
	for mi in glb.find_children("*", "MeshInstance3D", true, false):
		var n := String(mi.name)
		var m: Mesh = mi.mesh
		if not saved.has(m):
			saved[m] = _save_mesh(m, String(m.resource_name) if m.resource_name != "" else n)
		var node := MeshInstance3D.new()
		node.name = n
		node.mesh = saved[m]
		node.transform = _xf(mi, glb)
		var dress := n.begins_with("moss") or n.begins_with("mushroom") or n.begins_with("bone") or n.begins_with("bedding")
		if not dress:
			node.material_override = mat   # (the dressing keeps its own materials: the glow, the bone colour)
		if dress:
			node.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
			dressing.add_child(node)
		elif n.begins_with("cave"):
			node.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_DOUBLE_SIDED
			rock.add_child(node)
		else:
			node.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF if n.begins_with("rock") and mi.scale.x < 0.25 else GeometryInstance3D.SHADOW_CASTING_SETTING_ON
			scatter.add_child(node)
	# the trimesh collision the importer made of «cave_col-colonly»
	for cs in glb.find_children("*", "CollisionShape3D", true, false):
		var body := StaticBody3D.new()
		body.name = "Collision"
		var shape := CollisionShape3D.new()
		shape.name = "Shape"
		if cs.shape is ConcavePolygonShape3D:
			(cs.shape as ConcavePolygonShape3D).backface_collision = true   # (a body never slips into the rock from behind)
		ResourceSaver.save(cs.shape, DIR + "meshes/cave_col_shape.res")
		shape.shape = load(DIR + "meshes/cave_col_shape.res")
		var owner_body := cs.get_parent() as Node3D
		body.transform = _xf(owner_body, glb) if owner_body else Transform3D()
		body.add_child(shape)
		root.add_child(body)
		break
	# dark inside: interior probes along every tunnel segment and over every chamber, from 1.5 m behind the mouth in
	var dark := Node3D.new()
	dark.name = "Dark"
	root.add_child(dark)
	var plan = side.plan
	var E := _v3(side.entrance.point)
	var nrm := _v3(side.entrance.normal)
	PLANE_O = E
	PLANE_N = nrm
	var k := 0
	for t in plan.tunnels:
		for i in range(t.points.size() - 1):
			var a := _v3(t.points[i])
			var b := _v3(t.points[i + 1])
			var r: float = max(float(t.radius[i]), float(t.radius[i + 1]))
			# a segment that starts at the mouth: its probe starts 1.5 m inside the ground plane
			var da := (a - E).dot(nrm)
			var db := (b - E).dot(nrm)
			if da > -1.5 and db > -1.5:
				continue
			if da > -1.5:
				a = a + (b - a) * clampf((-1.5 - da) / (db - da), 0.0, 1.0)
			elif db > -1.5:
				b = b + (a - b) * clampf((-1.5 - db) / (da - db), 0.0, 1.0)
			var mid := (a + b) * 0.5 + Vector3.UP * r * 0.5
			var hor := Vector3(b.x - a.x, 0, b.z - a.z).length()
			_probe(dark, "tunnel_%02d" % k, mid, b - a, Vector3(r * 2.4, absf(b.y - a.y) + r * 2.4, hor + r * 1.2))
			k += 1
	for c in plan.chambers:
		var C := _v3(c.center)
		_probe(dark, "chamber_%02d" % k, C + Vector3.UP * float(c.height) * 0.45,
			Vector3.FORWARD, Vector3(float(c.radius) * 2.6, float(c.height) * 1.4, float(c.radius) * 2.6))
		k += 1
	var lights := Node3D.new()
	lights.name = "Lights"
	root.add_child(lights)
	for i in side.lights.size():
		var L = side.lights[i]
		var o := OmniLight3D.new()
		o.name = "LIGHT_%02d" % i
		o.position = _v3(L.pos)
		o.light_color = Color(1.0, 0.72, 0.45)
		o.light_energy = 0.8 if L.kind == "chamber" else 0.5
		o.omni_range = float(L.range)
		o.shadow_enabled = L.kind == "chamber"
		o.visible = bool(side.get("lights_on", true))
		lights.add_child(o)
	# the dressing's glow: a dim light per glowing clump (emission alone lights nothing round it), and the lair's mark
	var dr = side.get("dressing")
	if dr is Dictionary:
		var glow := Node3D.new()
		glow.name = "Glow"
		root.add_child(glow)
		var gi := 0
		for g in dr.get("glow", []):
			var o := OmniLight3D.new()
			o.name = "GLOW_%02d" % gi
			o.position = _v3(g.pos)
			o.light_color = Color(String(g.color))
			o.light_energy = 0.45
			o.omni_range = float(g.range)
			o.omni_attenuation = 1.6
			o.shadow_enabled = false
			glow.add_child(o)
			gi += 1
		if dr.get("lair") is Dictionary:
			var lair := Marker3D.new()
			lair.name = "Lair"   # where the cave's dweller sleeps: the game may spawn or path something here
			lair.position = _v3(dr.lair.pos)
			lair.set_meta("radius", float(dr.lair.radius))
			root.add_child(lair)
	var mk := Marker3D.new()
	mk.name = "Entrance"
	mk.transform = Transform3D(Basis.looking_at(-nrm, Vector3.UP if absf(nrm.y) < 0.99 else Vector3.FORWARD), E)
	root.add_child(mk)
	_own(root, root)
	var ps := PackedScene.new()
	ps.pack(root)
	var err := ResourceSaver.save(ps, DIR + name + ".tscn")
	print("CAVE_SCENE ", err, " meshes ", saved.size(), " probes ", k)
	quit()
