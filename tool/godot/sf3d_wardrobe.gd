## The fitting room (built by landmarks.wardrobe() from the armour mode «Броня», which also puts in the texts of the
## interface language for the markers in the strings): the character with every fitted
## piece put on through SF3DEquip, its clips to play, the pieces on and off, and a camera that orbits the character
## (left drag), pans (right drag) and zooms (wheel).
##
## The clips in blocks: the character's own (the first) and the animation gallery's groups (tool/anim_gallery.py;
## gallery.json lists them). A gallery block is loaded when it is picked (its GLB of clips, no mesh, read at run time),
## made first when it is not ready (its cmd: Blender retargets its clips onto this character, a loader meanwhile);
## each loaded block is an AnimationLibrary of its key. Picking a block that has weapons in its clips puts on a piece of
## that kind (a two-hander, a sword, a shield, an axe, a bow).
##
## A picture, then quit: godot --path <project> -- --shot=out.png [--anim=walk | --anim=two_handed_sword/twohand_idle_loop] [--at=0.5] [--yaw=30] [--zoom=2] [--off=item,item]
## [--nolayers] [--nokeep] [--keepflex=30] [--pitch=-0.5] [--rise=0.3] (the look down, the point looked at raised by that share of the height)
## [--focus=RightHand] (the point looked at: that bone, where the clip has it when the picture is taken)
## [--face=<line> [--face_at=1.5]] (a face line said from the start: a lip-sync or a face recording copied to res://face;
## --face_at holds its face at that moment, without the sound - for a picture)
## [--dark] (the lights down to a glimmer: magic eyes judged in the dark) [--target=x,y,z] (the world point looked at)
## [--focus=eyes] (the camera on the magic eyes as the clip holds the head)
## [--eyes_light=0|1] [--eyes_halo=0..1] (the magic eyes' light and halo over what the model says: a check)
## Magic eyes (MagicEye_* meshes, SF3D «Eyes → Magic»): sf3d_magic_eyes.gd brings them to life (pulse, soft halo, the
## socket's light) and the environment's glow is turned on for them.
extends Node3D

const Equip = preload("sf3d_equip.gd")
const MagicEyes = preload("sf3d_magic_eyes.gd")

@export var character: PackedScene
@export var pieces: Array[PackedScene] = []

var _model: Node3D
var _player: AnimationPlayer
var _cam := Camera3D.new()
var _yaw := 0.0
var _pitch := -0.12
var _dist := 3.0
var _target := Vector3.ZERO
var _worn := {}   # piece name -> its meshes
var _repeat := true
var _list := ItemList.new()
var _block := OptionButton.new()
var _blocks := []   # [{key, label, weapons: [kinds], clips: [[the clip's name in the player, its label]], state, ...}]
# a gallery block's state: "ready" (made, not loaded), "none" (to be made), "building" (its cmd running: pid, t0),
# "loading", "loaded", "error" (msg)
var _status := Label.new()
var _bar := ProgressBar.new()
var _pending := ""   # the clip to play once its block is loaded
var _boxes := {}   # piece -> its tick
var _args := {}   # --key=value after «--»
var _h := 1.0     # the character's height
const THROW_AT := 0.56   # where in a throwing clip the spear leaves the hand (blender_humanoid_anim.SPEAR_THROW's release)
var _flying := {}   # a thrown spear's mesh -> {copy: its flying copy, v: its velocity}
const NOCK := [0.22, 0.7]   # where in a shooting clip the arrow is on the string, the string drawn (blender_humanoid_anim.BOW_SHOOT)
var _bows := {}   # a bow's mesh -> {surf: its string's surface, tips: [the string's ends, in the mesh], string: [2 drawn halves], arrow}
const FACE_DIR := "res://face"   # the character's face lines (<stem>.face.json + its sound), copied by landmarks.wardrobe()
var _faces := PackedStringArray()
var _face: Node   # the FaceCurvesPlayer of the line being said (face_curves_player.gd beside this script)
var _voice: AudioStreamPlayer3D
var _face_hold := -1.0   # a line's face held at this moment (a picture), else < 0
var _env: Environment
var _sun: DirectionalLight3D
var _magic: Node   # the magic eyes' controller (sf3d_magic_eyes.gd), when the character has them


func _ready() -> void:
	_model = character.instantiate()
	add_child(_model)
	var box := _bounds(_model)
	_target = box.get_center()
	_h = box.size.y
	_dist = maxf(box.size.y, box.size.x) * 1.2
	for a in OS.get_cmdline_user_args():
		var kv := a.trim_prefix("--").split("=", true, 1)
		_args[kv[0]] = kv[1] if kv.size() > 1 else ""
	# (--nokeep: a shield as the clip has it, through a leg or not; with --keepdebug worked out and printed, not applied)
	Equip.keep_off_body = not _args.has("nokeep") or _args.has("keepdebug")
	Equip.keep_apply = not _args.has("nokeep")
	Equip.keep_flex = float(_args.get("keepflex", str(Equip.keep_flex)))   # (--keepflex=0: the elbow not bent)
	Equip.keep_debug = _args.has("keepdebug")   # (the correction printed every frame; the shot not seeked: the clip played from its start)
	Equip.springs = not _args.has("nosprings")   # (hair's spring bones off: the strands with the head, as made)
	var layers = JSON.parse_string(FileAccess.get_file_as_string("res://layers.json")) if FileAccess.file_exists("res://layers.json") else {}
	for p in pieces:   # (layers.json: the layers set by hand in the editor, by the piece's name)
		var nm := p.resource_path.get_file().get_basename().trim_prefix("wear_")
		_worn[nm] = Equip.wear(_model, p, "", float(layers.get(nm, -1.0)) if layers is Dictionary else -1.0)
	var under = JSON.parse_string(FileAccess.get_file_as_string("res://under.json")) if FileAccess.file_exists("res://under.json") else {}
	if under is Dictionary:   # (the lower layers' parts out over the higher ones: hidden while those are shown)
		for lo in under:
			for up in under[lo]:
				if _worn.has(lo) and _worn.has(up):
					Equip.hide_under(_worn[lo], _worn[up], under[lo][up])
	for n in String(_args.get("off", "")).split(",", false):   # --off=item,item: put on, taken off at once (as unticked)
		if _worn.has(n):
			Equip.show(_worn[n], false)
	var players := _model.find_children("*", "AnimationPlayer", true, false)
	if players.size() > 0:
		_player = players[0]
		_player.animation_finished.connect(func(n): if _repeat: _player.play(n))
	_gallery()
	_faces = _face_lines()
	_stage(box)
	_magic = MagicEyes.apply(_model)
	if _magic:
		MagicEyes.glow(_env)
		if _args.has("eyes_light"):   # (a check: --eyes_light=0|1, --eyes_halo=0..1 over what the model says)
			_magic.set_lit(String(_args["eyes_light"]) == "1")
		if _args.has("eyes_halo"):
			_magic.cfg["halo"] = float(_args["eyes_halo"])
			_magic._apply_cfg()
	if _args.has("dark"):   # (night: the eyes' own light judged)
		_env.background_color = Color(0.01, 0.01, 0.014)
		_env.ambient_light_energy = 0.04
		_env.reflected_light_source = Environment.REFLECTION_SOURCE_BG   # (the sky's reflections dark too)
		_sun.light_energy = 0.03
	_ui()
	_place_camera()
	var args := _args
	var want := String(args.get("anim", ""))
	var at := [0, -1]   # the block and the clip played first: --anim's, else the first idle one of the own clips
	for b in _blocks.size():
		var clips: Array = _blocks[b]["clips"]
		for i in clips.size():
			var n := String(clips[i][0])
			if want != "" and (n == want or n.get_file() == want):
				at = [b, i]
				break
			if want == "" and b == 0 and at[1] < 0 and "idle" in n.to_lower():
				at = [b, i]
		if want != "" and at[1] >= 0:
			break
	if not _blocks.is_empty():
		_block.select(at[0])
		if at[0] > 0 and at[1] >= 0:
			_pending = String(_blocks[at[0]]["clips"][at[1]][0])
		# (a gallery clip asked for: its block's weapons on, as when it is picked - unless --off says what is off)
		_show_block(at[0], at[0] > 0 and not _args.has("off"))
		var clip := maxi(at[1], 0)
		if at[0] == 0 and _list.item_count > clip:
			_list.select(clip)
			_list.ensure_current_is_visible()
			_play(_list.get_item_metadata(clip))
	if args.has("face"):
		_say(String(args["face"]), float(args.get("face_at", "-1")))
	if args.has("shot") or args.has("yaw"):   # (the view also for a recording: godot ... --write-movie f.png -- --yaw=..)
		_yaw = deg_to_rad(float(args.get("yaw", "0")))
		_dist /= float(args.get("zoom", "1"))
		_pitch = float(args.get("pitch", str(_pitch)))
		_target.y += float(args.get("rise", "0")) * box.size.y
		if args.has("target"):   # (a close look: --target=x,y,z, the world point looked at; --focus overrides it)
			var xyz := String(args["target"]).split(",")
			_target = Vector3(float(xyz[0]), float(xyz[1]), float(xyz[2]))
		_place_camera()
	if args.has("shot"):
		while at[0] > 0 and not String(_blocks[at[0]]["state"]) in ["loaded", "error"]:   # (the block made and loaded first)
			await get_tree().create_timer(0.5).timeout
		_shoot(args["shot"], float(args.get("at", "0.5")), String(args.get("focus", "")))


# a spear thrown (a clip with «throw» in its name): at the release it leaves the hand - a copy of it, not skinned, flies
# on from where it was along its way and falls; it is back in the hand when the clip starts again
func _process(dt: float) -> void:
	if _face_hold >= 0.0 and is_instance_valid(_face):
		_face.call("evaluate", _face_hold)
	if _player == null:
		return
	_wait_blocks(dt)
	var clip := String(_player.current_animation)
	var anim: Animation = _player.get_animation(clip) if clip != "" else null
	var t := _player.current_animation_position / anim.length if anim and anim.length > 0 else 0.0
	var throwing := "throw" in clip.to_lower()
	for mi in _spears():
		var f = _flying.get(mi)
		if throwing and t >= THROW_AT:
			if f == null:
				f = _launch(mi)
				if f.is_empty():
					continue
				_flying[mi] = f
			f["v"] += Vector3.DOWN * 9.8 * _h / 1.75 * dt
			var c: MeshInstance3D = f["copy"]
			c.global_position += f["v"] * dt
			var fwd: Vector3 = f["v"].normalized()
			c.global_basis = Basis(Quaternion(f["axis"], fwd)) * f["basis"]
		elif f != null:
			f["copy"].queue_free()
			_flying.erase(mi)
			mi.visible = true
	var shooting := "bow" in clip.to_lower() and t >= NOCK[0] and t < NOCK[1]
	for mi in _bow_meshes():
		_draw_bow(mi, shooting)


# a bow in a shooting clip: from the nock to the loose an arrow lies on the string, the string drawn to the right hand
# (its two halves from the tips to the fingers; the bow's own straight string hidden meanwhile)
func _bow_meshes() -> Array:
	var out := []
	for k in _worn:
		if String(k) == "bow" or String(k).begins_with("bow_"):
			for mi in _worn[k]:
				if is_instance_valid(mi) and mi.skin != null and "__hold_" in String(mi.name):
					out.append(mi)
	return out


func _bow_of(mi: MeshInstance3D) -> Dictionary:
	if _bows.has(mi):
		return _bows[mi]
	var b := {}
	var best := -1
	var fewest := 1 << 30
	for si in mi.mesh.get_surface_count():   # the string: the surface of the fewest vertices (a thin rope tip to tip)
		var n: int = (mi.mesh.surface_get_arrays(si)[Mesh.ARRAY_VERTEX] as PackedVector3Array).size()
		if n < fewest:
			fewest = n
			best = si
	if best >= 0 and mi.mesh.get_surface_count() > 1:
		var vs: PackedVector3Array = mi.mesh.surface_get_arrays(best)[Mesh.ARRAY_VERTEX]
		var box := AABB(vs[0], Vector3.ZERO)
		for v in vs:
			box = box.expand(v)
		var ax := 0 if box.size.x >= box.size.y and box.size.x >= box.size.z else (1 if box.size.y >= box.size.z else 2)
		var lo := Vector3.ZERO
		var hi := Vector3.ZERO
		var nl := 0
		var nh := 0
		for v in vs:   # the string's two ends: the middles of its vertices at either end
			if v[ax] < box.get_center()[ax]:
				lo += v
				nl += 1
			else:
				hi += v
				nh += 1
		b = {"surf": best, "tips": [lo / maxi(nl, 1), hi / maxi(nh, 1)], "string": [], "arrow": null}
		var rope := StandardMaterial3D.new()
		rope.albedo_color = Color(0.85, 0.8, 0.65)
		var wood := StandardMaterial3D.new()
		wood.albedo_color = Color(0.45, 0.3, 0.15)
		for i in 2:
			var c := MeshInstance3D.new()
			var cy := CylinderMesh.new()
			cy.top_radius = 0.0018 * _h
			cy.bottom_radius = 0.0018 * _h
			cy.height = 1.0
			cy.radial_segments = 5
			cy.material = rope
			c.mesh = cy
			c.visible = false
			add_child(c)
			b["string"].append(c)
		var ar := MeshInstance3D.new()
		var sh := CylinderMesh.new()
		sh.top_radius = 0.0028 * _h
		sh.bottom_radius = 0.0028 * _h
		sh.height = 1.0
		sh.radial_segments = 6
		sh.material = wood
		ar.mesh = sh
		ar.visible = false
		add_child(ar)
		b["arrow"] = ar
		b["hidden"] = StandardMaterial3D.new()
		b["hidden"].transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
		b["hidden"].albedo_color = Color(0, 0, 0, 0)
	_bows[mi] = b
	return b


func _bone_world(sk: Skeleton3D, suffix: String) -> Vector3:
	for i in sk.get_bone_count():
		if sk.get_bone_name(i).ends_with(suffix):
			return sk.global_transform * sk.get_bone_global_pose(i).origin
	return Vector3.INF


func _rod(c: MeshInstance3D, a: Vector3, b: Vector3) -> void:   # a unit cylinder from a to b
	var d := b - a
	if d.length() < 1e-5:
		c.visible = false
		return
	var y := d.normalized()
	var x := y.cross(Vector3.UP if absf(y.dot(Vector3.UP)) < 0.9 else Vector3.RIGHT).normalized()
	c.global_transform = Transform3D(Basis(x, y * d.length(), x.cross(y)), (a + b) * 0.5)   # (its own y stretched)
	c.visible = true


func _draw_bow(mi: MeshInstance3D, on: bool) -> void:
	var b := _bow_of(mi)
	if b.is_empty():
		return
	var sk := Equip.skeleton_of(_model)
	var hand := _bone_world(sk, "RightHandMiddle1") if sk else Vector3.INF
	if hand == Vector3.INF and sk:
		hand = _bone_world(sk, "RightHand")
	if not on or sk == null or hand == Vector3.INF:
		mi.set_surface_override_material(b["surf"], null)
		for c in b["string"]:
			c.visible = false
		b["arrow"].visible = false
		return
	var kb := _bind_of(mi, sk, b["surf"])
	if kb[1] < 0:
		return
	var M := sk.global_transform * sk.get_bone_global_pose(kb[1]) * mi.skin.get_bind_pose(kb[0])
	var t0: Vector3 = M * (b["tips"][0] as Vector3)
	var t1: Vector3 = M * (b["tips"][1] as Vector3)
	mi.set_surface_override_material(b["surf"], b["hidden"])
	_rod(b["string"][0], t0, hand)
	_rod(b["string"][1], t1, hand)
	var grip: Vector3 = (t0 + t1) * 0.5   # the arrow from the string at the fingers past the grip
	var way := (grip - hand).normalized()
	_rod(b["arrow"], hand - way * 0.01 * _h, grip + way * 0.12 * _h)


func _spears() -> Array:   # the held spears' meshes (their names carry «__point_»: SF3DEquip keeps their heads forward)
	var out := []
	for k in _worn:
		for mi in _worn[k]:
			if is_instance_valid(mi) and "__point_" in String(mi.name):
				out.append(mi)
	return out


# the skin's bind a rigid held thing is on (its first vertex's strongest: the skin lists the whole skeleton's) and its bone
func _bind_of(mi: MeshInstance3D, sk: Skeleton3D, surf := 0) -> Array:
	var arr := mi.mesh.surface_get_arrays(surf)
	var bs = arr[Mesh.ARRAY_BONES]
	var ws = arr[Mesh.ARRAY_WEIGHTS]
	var k := 0
	if bs is PackedInt32Array and ws is PackedFloat32Array and bs.size() >= 4:
		var n: int = bs.size() / maxi(1, (arr[Mesh.ARRAY_VERTEX] as PackedVector3Array).size())
		for j in n:
			if ws[j] > ws[k]:
				k = j
		k = bs[k]
	var nm := mi.skin.get_bind_name(k)
	return [k, sk.find_bone(nm) if nm != StringName() else mi.skin.get_bind_bone(k)]


func _launch(mi: MeshInstance3D) -> Dictionary:   # the spear's copy where it is now, its velocity along its head's way
	var sk := Equip.skeleton_of(_model)
	if sk == null or mi.skin == null:
		return {}
	var kb := _bind_of(mi, sk)
	var k: int = kb[0]
	var bone: int = kb[1]
	if bone < 0:
		return {}
	var c := MeshInstance3D.new()
	c.mesh = mi.mesh
	for i in mi.get_surface_override_material_count():
		c.set_surface_override_material(i, mi.get_surface_override_material(i))
	add_child(c)
	c.global_transform = sk.global_transform * sk.get_bone_global_pose(bone) * mi.skin.get_bind_pose(k)
	var box := mi.mesh.get_aabb()
	var ax := Vector3.ZERO   # its long axis (the mesh's longest side), the head's end the farther from the hand
	var sz := box.size
	ax = Vector3.RIGHT if sz.x >= sz.y and sz.x >= sz.z else (Vector3.UP if sz.y >= sz.z else Vector3.BACK)
	var hand := (sk.global_transform * sk.get_bone_global_pose(bone)).origin
	var world_ax := (c.global_basis * ax).normalized()
	var centre := c.global_transform * box.get_center()
	if (centre - hand).dot(world_ax) < 0:
		world_ax = -world_ax
	mi.visible = false
	return {"copy": c, "v": world_ax * 9.0 * _h / 1.75 + Vector3.UP * 1.5 * _h / 1.75, "axis": world_ax, "basis": c.global_basis}


func _clips() -> Array:
	return Array(_player.get_animation_list()) if _player else []


# the gallery's blocks as gallery.json lists them, none loaded yet
func _gallery() -> void:
	if _player == null:
		return
	_blocks = [{"key": "", "label": "{{js:gd.own_clips}}", "weapons": [], "clips": _clips().map(func(c): return [c, c]),
				"state": "loaded"}]
	if not FileAccess.file_exists("res://gallery.json"):
		return
	var d = JSON.parse_string(FileAccess.get_file_as_string("res://gallery.json"))
	if not (d is Dictionary):
		return
	for b in d.get("blocks", []):
		var key := String(b["key"])
		_blocks.append({"key": key, "label": b.get("label", key), "weapons": b.get("weapons", []), "glb": String(b["glb"]),
						"cmd": b.get("cmd", []), "state": "ready" if b.get("ready", false) else "none", "json": b["clips"],
						"clips": b["clips"].map(func(c): return [key + "/" + String(c["id"]), String(c.get("label", c["id"]))])})


# a block's clips into the list (picked by hand: its weapons put on); a gallery block not loaded is made / loaded first
func _show_block(b: int, arm := true) -> void:
	_list.clear()
	if arm:
		for w in _blocks[b]["weapons"]:
			_arm(String(w))
	if String(_blocks[b]["state"]) != "loaded":
		_get_block(b)
		_loader()
		return
	for c in _blocks[b]["clips"]:
		var i := _list.add_item(String(c[1]))
		_list.set_item_metadata(i, c[0])
		_list.set_item_tooltip(i, String(c[0]))
	_loader()


# make it (its cmd, in the background; _process waits for its .done) or load it
func _get_block(b: int) -> void:
	var blk: Dictionary = _blocks[b]
	match String(blk["state"]):
		"ready":
			_load_block(b)
		"none", "error":
			var glb := String(blk["glb"])
			for f in [glb + ".done", glb + ".error"]:
				if FileAccess.file_exists(f):
					DirAccess.remove_absolute(f)
			var cmd: Array = blk["cmd"]
			if cmd.is_empty():
				blk["state"] = "error"
				blk["msg"] = "no cmd"
				return
			blk["pid"] = OS.create_process(String(cmd[0]), PackedStringArray(cmd.slice(1)))
			blk["t0"] = Time.get_ticks_msec()
			blk["state"] = "building" if int(blk["pid"]) > 0 else "error"
			blk["msg"] = "" if int(blk["pid"]) > 0 else String(cmd[0])


# its GLB read now (a frame drawn first, so the loader shows): its clips into the character's player as its library;
# a track kept when its bone is in the character's skeleton, its path made the character's own
func _load_block(b: int) -> void:
	var blk: Dictionary = _blocks[b]
	blk["state"] = "loading"
	_loader()
	await get_tree().process_frame
	await get_tree().process_frame
	var doc := GLTFDocument.new()
	var st := GLTFState.new()
	var sk := Equip.skeleton_of(_model)
	if doc.append_from_file(String(blk["glb"]), st) != OK or sk == null:
		blk["state"] = "error"
		blk["msg"] = String(blk["glb"])
		_loader()
		return
	var inst: Node = doc.generate_scene(st)
	var found := inst.find_children("*", "AnimationPlayer", true, false)
	var lib := AnimationLibrary.new()
	var clips := []
	var sk_path := String(_player.get_node(_player.root_node).get_path_to(sk))
	var src: AnimationPlayer = found[0] if found.size() > 0 else null
	for c in blk["json"]:
		var id := String(c["id"])
		if src and not src.has_animation(id):   # (Godot's import may take a «_loop» off a clip's name, looping it)
			for cut in ["_loop", "-loop", "loop"]:
				if id.ends_with(cut) and src.has_animation(id.trim_suffix(cut)):
					id = id.trim_suffix(cut)
					break
		if src == null or not src.has_animation(id):
			continue
		var a: Animation = src.get_animation(id).duplicate(true)
		for t in range(a.get_track_count() - 1, -1, -1):
			var bone := a.track_get_path(t).get_concatenated_subnames()
			if bone == "" or sk.find_bone(bone) < 0:
				a.remove_track(t)
			else:
				a.track_set_path(t, NodePath(sk_path + ":" + bone))
		a.loop_mode = Animation.LOOP_LINEAR if c.get("loop", false) else Animation.LOOP_NONE
		lib.add_animation(id, a)
		clips.append([String(blk["key"]) + "/" + id, String(c.get("label", id))])
	inst.free()
	if clips.is_empty():
		blk["state"] = "error"
		blk["msg"] = String(blk["glb"])
		_loader()
		return
	if _player.has_animation_library(String(blk["key"])):
		_player.remove_animation_library(String(blk["key"]))
	_player.add_animation_library(String(blk["key"]), lib)
	for c in clips:   # the clip asked for (--anim), by its name before the import's cut
		if _pending != "" and (String(c[0]) == _pending or _pending == String(c[0]) + "_loop"):
			_pending = String(c[0])
	blk["clips"] = clips
	blk["state"] = "loaded"
	if _block.selected == b:
		_show_block(b, false)
		var at := 0
		for i in clips.size():
			if String(clips[i][0]) == _pending:
				at = i
		_pending = ""
		if _list.item_count > at:
			_list.select(at)
			_list.ensure_current_is_visible()
			_play(_list.get_item_metadata(at))


# the picked block's state under the blocks' list: a bar and a line while it is made or loaded, the reason if it failed
func _loader() -> void:
	var b := _block.selected
	var st := String(_blocks[b]["state"]) if b >= 0 and b < _blocks.size() else "loaded"
	_bar.visible = st in ["building", "loading", "ready", "none"]
	_status.visible = st != "loaded"
	match st:
		"building":
			_status.text = "{{js:gd.block_building}}".format([int((Time.get_ticks_msec() - int(_blocks[b]["t0"])) / 1000)])
		"error":
			_status.text = "{{js:gd.block_failed}}" + String(_blocks[b].get("msg", ""))
		_:
			_status.text = "{{js:gd.block_loading}}"


# the blocks being made: loaded when Blender is done
var _poll := 0.0
func _wait_blocks(dt: float) -> void:
	_poll += dt
	if _poll < 0.5:
		return
	_poll = 0.0
	for b in _blocks.size():
		var blk: Dictionary = _blocks[b]
		if String(blk["state"]) != "building":
			continue
		var glb := String(blk["glb"])
		if FileAccess.file_exists(glb + ".done"):
			_load_block(b)
		elif FileAccess.file_exists(glb + ".error") or not OS.is_process_running(int(blk["pid"])):
			blk["state"] = "error"
			blk["msg"] = FileAccess.get_file_as_string(glb + ".error").strip_edges().right(300) if FileAccess.file_exists(glb + ".error") else String(blk["cmd"][0])
	_loader()


# a piece of a gallery weapon kind ticked (its hands' other pieces unticked by the tick): by its name, else by its grip
func _arm(kind: String) -> void:
	var pick := ""
	for name in _boxes:
		var n := String(name).to_lower()
		var named := n.begins_with("shield") if kind == "shield" else (kind in n and not (kind == "sword" and "greatsword" in n))
		if named:
			pick = name
			break
	if pick == "" and kind in ["sword", "greatsword"]:
		for name in _boxes:
			var n := String(name).to_lower()
			if "spear" in n or "bow" in n or "shield" in n:
				continue
			var two := false
			var held := false
			for mi in _worn[name]:
				if is_instance_valid(mi) and mi.has_meta("sf3d_hold"):
					held = true
					two = two or String(mi.get_meta("sf3d_two", "")) != ""
			if held and two == (kind == "greatsword"):
				pick = name
				break
	if pick != "" and not _boxes[pick].button_pressed:
		_boxes[pick].button_pressed = true


func _play(clip: String) -> void:
	if _player:
		_player.play(clip)
		# (another clip: the pose jumps - spring bones of hair and hems start from its first frame, not flung through the
		# legs: a stride begun from the rest pose left a tunic's hem behind the thigh)
		await get_tree().process_frame
		await get_tree().process_frame
		Equip.reset_springs(_model)


func _bounds(root: Node) -> AABB:
	var box := AABB()
	var first := true
	for n in root.find_children("*", "MeshInstance3D", true, false):
		var b: AABB = n.global_transform * n.get_aabb()
		box = b if first else box.merge(b)
		first = false
	return box


func _stage(box: AABB) -> void:
	var env := WorldEnvironment.new()
	env.environment = Environment.new()
	env.environment.background_mode = Environment.BG_COLOR
	env.environment.background_color = Color(0.17, 0.18, 0.2)
	env.environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	env.environment.ambient_light_color = Color(0.55, 0.57, 0.62)
	# (reflections from a neutral sky, the background still the flat colour above: with only that 0.17 grey to mirror,
	# polished steel - Tripo's plates, metal 1, roughness ~0.25 - came out near black while its picture is light steel)
	var sky_mat := ProceduralSkyMaterial.new()
	sky_mat.sky_top_color = Color(0.66, 0.68, 0.72)
	sky_mat.sky_horizon_color = Color(0.8, 0.8, 0.82)
	sky_mat.ground_horizon_color = Color(0.5, 0.49, 0.47)
	sky_mat.ground_bottom_color = Color(0.24, 0.23, 0.22)
	var sky := Sky.new()
	sky.sky_material = sky_mat
	env.environment.sky = sky
	env.environment.reflected_light_source = Environment.REFLECTION_SOURCE_SKY
	add_child(env)
	_env = env.environment
	var sun := DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-50, 35, 0)
	sun.shadow_enabled = true
	add_child(sun)
	_sun = sun
	var floor := MeshInstance3D.new()
	var plane := PlaneMesh.new()
	plane.size = Vector2.ONE * maxf(box.size.y, 1.0) * 4
	floor.mesh = plane
	var mat := StandardMaterial3D.new()
	mat.albedo_color = Color(0.32, 0.33, 0.35)
	mat.roughness = 0.95
	floor.material_override = mat
	floor.position.y = box.position.y
	add_child(floor)
	_cam.near = maxf(box.size.y, 0.01) * 0.01
	_cam.far = maxf(box.size.y, 1.0) * 50
	add_child(_cam)
	_cam.current = true


func _ui() -> void:
	var layer := CanvasLayer.new()
	add_child(layer)
	var panel := PanelContainer.new()
	panel.position = Vector2(10, 10)
	layer.add_child(panel)
	# (scrolled: many pieces put on go on past the window's bottom; the wheel over it scrolls it, not the camera)
	var scroll := ScrollContainer.new()
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	panel.add_child(scroll)
	var fit := func(): scroll.custom_minimum_size = Vector2(260, maxf(200.0, get_viewport().get_visible_rect().size.y - 40.0))
	fit.call()
	get_viewport().size_changed.connect(fit)
	var box := VBoxContainer.new()
	box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	scroll.add_child(box)
	box.add_child(_label("{{js:gd.animations}}"))
	for b in _blocks:   # (the gallery's groups: each checked on its own)
		_block.add_item(String(b["label"]))
	_block.item_selected.connect(func(b):
		_show_block(b)
		if _list.item_count > 0:
			_list.select(0)
			_play(_list.get_item_metadata(0)))
	if _blocks.size() > 1:
		box.add_child(_block)
		_bar.indeterminate = true
		_bar.custom_minimum_size = Vector2(230, 8)
		_bar.show_percentage = false
		_bar.visible = false
		box.add_child(_bar)
		_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		_status.custom_minimum_size = Vector2(230, 0)
		_status.visible = false
		box.add_child(_status)
	_list.custom_minimum_size = Vector2(230, 240)
	_list.item_selected.connect(func(i): _play(_list.get_item_metadata(i)))
	box.add_child(_list)
	var rep := CheckBox.new()
	rep.text = "{{js:gd.loop}}"
	rep.button_pressed = true
	rep.toggled.connect(func(on): _repeat = on)
	box.add_child(rep)
	var lay := CheckBox.new()   # SF3DEquip's layers: a piece under another hidden where it comes out over it
	lay.text = "{{js:gd.layers}}"
	lay.tooltip_text = "{{js:gd.layers_title}}"
	lay.button_pressed = not _args.has("nolayers")
	lay.toggled.connect(func(on):
		for n in _worn:
			Equip.layers(_worn[n], on))
	if not lay.button_pressed:
		lay.toggled.emit(false)
	box.add_child(lay)
	box.add_child(_label("{{js:gd.speed}}"))
	var speed := HSlider.new()
	speed.min_value = 0.1
	speed.max_value = 2.0
	speed.step = 0.05
	speed.value = 1.0
	speed.value_changed.connect(func(v): if _player: _player.speed_scale = v)
	box.add_child(speed)
	if _magic:   # the magic eyes' brightness, light, halo, pulse and the scene's glow, live
		box.add_child(MagicEyes.panel(func(): return _magic, _env, {"title": "{{js:gd.mg_title}}", "strength": "{{js:gd.mg_strength}}", "halo": "{{js:gd.mg_halo}}", "light": "{{js:gd.mg_light}}",
		"light_energy": "{{js:gd.mg_light_energy}}", "light_range": "{{js:gd.mg_light_range}}", "pulse_speed": "{{js:gd.mg_pulse_speed}}",
		"pulse": "{{js:gd.mg_pulse}}", "flicker": "{{js:gd.mg_flicker}}", "glow": "{{js:gd.mg_glow}}"}))
	if not _faces.is_empty():   # the face lines: picked = said (the sound with it), ▶ again
		box.add_child(_label("{{js:gd.face_lines}}"))
		var lines := OptionButton.new()
		lines.fit_to_longest_item = false
		lines.custom_minimum_size = Vector2(230, 0)
		lines.clip_text = true
		for f in _faces:
			lines.add_item(f)
		var pick := String(_args.get("face", ""))
		if pick in _faces:
			lines.select(_faces.find(pick))
		lines.item_selected.connect(func(i): _say(_faces[i]))
		box.add_child(lines)
		var again := Button.new()
		again.text = "{{js:gd.face_say}}"
		again.pressed.connect(func(): if lines.selected >= 0: _say(_faces[lines.selected]))
		box.add_child(again)
	box.add_child(_label("{{js:gd.pieces}}"))
	var boxes := _boxes
	for name in _worn:
		var cb := CheckBox.new()
		cb.text = name
		cb.button_pressed = not (name in String(_args.get("off", "")).split(",", false))
		# one thing in a hand: ticking a weapon unticks the others held in a hand it takes (a two-hander takes both); one
		# mail cape: a coif and a pelerine are the same garment's two cuts - ticking one unticks the other
		cb.toggled.connect(func(on):
			if on:
				for other in boxes:
					if other != name and boxes[other].button_pressed and _takes(other).any(func(h): return h in _takes(name)):
						boxes[other].button_pressed = false
			Equip.show(_worn[name], on))
		boxes[name] = cb
		box.add_child(cb)
		var meshes: Array = _worn[name]
		if not meshes.is_empty() and meshes[0].has_meta("sf3d_cloth"):   # a cloak: a wind from the front swings it
			var sim = meshes[0].get_meta("sf3d_cloth")
			box.add_child(_label("{{js:gd.wind}}"))
			var wind := HSlider.new()
			wind.min_value = 0
			wind.max_value = 1
			wind.step = 0.05
			wind.value = float(_args.get("wind", "0"))
			var blow := func(v): if is_instance_valid(sim): sim.external_force = Vector3(0, 0.4 * v, -3.0 * v)   # heights/s², against SF3DEquip.Cloth.GRAVITY's 4
			blow.call(wind.value)
			wind.value_changed.connect(blow)
			box.add_child(wind)
		var total := Equip.arrows(_worn[name], 1 << 20)
		if total > 0:   # a quiver: how many arrows are left
			box.add_child(_label("{{js:gd.arrows}}"))
			var ar := HSlider.new()
			ar.min_value = 0
			ar.max_value = total
			ar.step = 1
			ar.value = total
			ar.value_changed.connect(func(v): Equip.arrows(_worn[name], int(v)))
			box.add_child(ar)
	box.add_child(_label("{{js:gd.mouse_hint}}"))
	var taken := []   # (put on together, two in a hand or two mail capes: the first kept, the others unticked)
	for name in boxes:
		if not boxes[name].button_pressed:
			continue
		var hs := _takes(name)
		if hs.any(func(h): return h in taken):
			boxes[name].button_pressed = false
		else:
			taken.append_array(hs)


const CAPES := ["coif", "pelerine"]   # the mail cape's cuts: one worn at a time (the coif takes the pelerine's place)


func _takes(name: String) -> Array:   # what a piece takes that no other may: its hands, the mail cape
	var out := _hands(name)
	if String(name).trim_prefix("proc_").get_slice("_", 0) in CAPES:
		out.append("cape")
	return out


func _hands(name: String) -> Array:   # the hands a piece holds in ("L", "R"): its grip's, and a two-hander's other one
	var out := []
	for mi in _worn.get(name, []):
		if is_instance_valid(mi) and mi.has_meta("sf3d_hold"):
			for h in String(mi.get_meta("sf3d_hold")) + String(mi.get_meta("sf3d_two", "")):
				if not h in out:
					out.append(h)
	if out.is_empty() and name.begins_with("shield"):   # a shield strapped on the forearm: its hand is not free (a shield's on the left)
		out.append("L")
	return out


func _label(text: String) -> Label:
	var l := Label.new()
	l.text = text
	return l


func _place_camera() -> void:
	var dir := Basis.from_euler(Vector3(_pitch, _yaw, 0)) * Vector3(0, 0, 1)
	_cam.look_at_from_position(_target + dir * _dist, _target)


func _unhandled_input(e: InputEvent) -> void:
	if e is InputEventMouseMotion:
		if e.button_mask & MOUSE_BUTTON_MASK_LEFT:
			_yaw -= e.relative.x * 0.01
			_pitch = clampf(_pitch - e.relative.y * 0.01, -1.4, 1.4)
		elif e.button_mask & MOUSE_BUTTON_MASK_RIGHT:
			var b := _cam.global_transform.basis
			_target += (-b.x * e.relative.x + b.y * e.relative.y) * _dist * 0.0015
		else:
			return
		_place_camera()
	elif e is InputEventMouseButton and e.pressed:
		if e.button_index == MOUSE_BUTTON_WHEEL_UP:
			_dist *= 0.9
		elif e.button_index == MOUSE_BUTTON_WHEEL_DOWN:
			_dist /= 0.9
		_place_camera()


func _shoot(path: String, at: float, focus := "") -> void:
	# (the clip put at the same moment every time: a little before «at», then played on to it - the modifiers' smoothing
	# settled - whenever its block came in)
	if _player and String(_player.current_animation) != "" and not _args.has("keepdebug"):
		_player.seek(maxf(at - 0.25, 0.0), true)
		Equip.reset_springs(_model)   # (hair's spring bones: from this pose, not flung by the seek)
		await get_tree().create_timer(minf(at, 0.25)).timeout
	else:
		await get_tree().create_timer(at).timeout
	if focus == "eyes" and _magic:   # (the magic eyes as the clip holds the head now)
		_target = _magic.centre_now()
		_place_camera()
		await RenderingServer.frame_post_draw
	elif focus != "":   # the camera on a bone as the clip has it now
		var sk := Equip.skeleton_of(_model)
		for i in (sk.get_bone_count() if sk else 0):
			if sk.get_bone_name(i).ends_with(focus):
				_target = sk.global_transform * sk.get_bone_global_pose(i).origin
				_place_camera()
				break
		await RenderingServer.frame_post_draw
	await RenderingServer.frame_post_draw
	get_viewport().get_texture().get_image().save_png(path)
	get_tree().quit()


# the face lines beside the character (landmarks.wardrobe() copies <stem>.face.json + <stem>.ogg|mp3|wav to res://face)
func _face_lines() -> PackedStringArray:
	var out := PackedStringArray()
	if not DirAccess.dir_exists_absolute(FACE_DIR):
		return out
	for f in DirAccess.get_files_at(FACE_DIR):
		if f.ends_with(".face.json") and _face_sound(f.trim_suffix(".face.json")) != "":
			out.append(f.trim_suffix(".face.json"))
	return out


func _face_sound(stem: String) -> String:
	for ext in [".ogg", ".mp3", ".wav"]:
		if ResourceLoader.exists(FACE_DIR.path_join(stem + ext)):
			return FACE_DIR.path_join(stem + ext)
	return ""


# a line said: its sound from the character, its face (blend shapes, and the head / eyes for its angle curves) by the
# project's FaceCurvesPlayer, on top of the clip playing; at >= 0: the face held at that moment, no sound
func _say(stem: String, at := -1.0) -> void:
	var sound := _face_sound(stem)
	if sound == "" or not ResourceLoader.exists("res://face_curves_player.gd"):
		return
	if is_instance_valid(_face):
		_face.queue_free()
	if _voice == null:
		_voice = AudioStreamPlayer3D.new()
		_voice.name = "Voice"
		_voice.position = Vector3(0, _h * 0.9, 0)
		_model.add_child(_voice)
	_voice.stop()
	_voice.stream = load(sound)
	_face = Node.new()
	_face.set_script(load("res://face_curves_player.gd"))
	_face.name = "FaceCurves"
	_face.set("audio", _voice)
	_face.set("face_root", _model)
	_face.set("clip_path", FACE_DIR.path_join(stem + ".face.json"))
	add_child(_face)
	_face_hold = at
	if at < 0.0:
		_voice.play()
