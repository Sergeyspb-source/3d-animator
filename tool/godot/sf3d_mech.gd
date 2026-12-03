class_name SF3DMech
extends Node
## A mechanical robot in the game (tool/mech_rig.py, mech_units.py): the glowing lines' pulse (materials named
## mech_glow_*, or any material with emission on) and a turret's aim by its bones.
##
##   var mech := SF3DMech.apply(model)        # a child that pulses the glow every frame
##   mech.aim_at(target_node_or_point)          # a turret (bones yaw + gun_L / gun_R, or a unit's mechN_yaw +
##                                              #   mechN_pitch) turns to it after the clip has played (a
##                                              #   SkeletonModifier3D), at aim_speed; null lets the clip lead again
##
## The clips keep playing under the aim (the ring's hover, the recoil); the aim only overrides the turning bones.

@export var pulse_hz := 0.7
@export var pulse := 0.35          ## the glow's swing, a share of its own strength
@export var aim_speed := 2.5       ## radians a second

var _mats: Array = []              # [material, base energy, phase]
var _t := 0.0
var _aim: Aim = null


static func apply(model: Node) -> SF3DMech:
	var m := SF3DMech.new()
	m.name = "SF3DMech"
	model.add_child(m)
	m._collect(model)
	return m


func _collect(model: Node) -> void:
	var k := 0
	for n in model.find_children("*", "MeshInstance3D", true, false):
		var mi := n as MeshInstance3D
		if mi.mesh == null:
			continue
		for s in mi.mesh.get_surface_count():
			var mat := mi.get_active_material(s)
			if not (mat is BaseMaterial3D):
				continue
			var bm := mat as BaseMaterial3D
			if not (String(bm.resource_name).begins_with("mech_glow") or bm.emission_enabled):
				continue
			var own := bm.duplicate() as BaseMaterial3D
			own.emission_enabled = true
			mi.set_surface_override_material(s, own)
			_mats.append([own, maxf(own.emission_energy_multiplier, 1.0), float(k) * 0.9])
			k += 1


func glow_count() -> int:
	return _mats.size()


func _process(delta: float) -> void:
	_t += delta
	for e in _mats:
		var m: BaseMaterial3D = e[0]
		m.emission_energy_multiplier = float(e[1]) * (1.0 + pulse * sin(TAU * pulse_hz * _t + float(e[2])))


## the turret's aim: target a Node3D (followed) or a Vector3 (world point); null stops aiming
func aim_at(target) -> void:
	if _aim == null:
		var skel := _skeleton(get_parent())
		if skel == null:
			return
		_aim = Aim.new()
		_aim.name = "SF3DMechAim"
		_aim.speed = aim_speed
		skel.add_child(_aim)
		_aim.setup(skel)
	_aim.target = target
	_aim.active = target != null


func aiming() -> bool:
	return _aim != null and _aim.active


func _skeleton(n: Node) -> Skeleton3D:
	if n is Skeleton3D:
		return n
	for c in n.get_children():
		var s := _skeleton(c)
		if s != null:
			return s
	return null


class Aim extends SkeletonModifier3D:
	var target = null
	var speed := 2.5
	var yaw_bone := -1
	var guns: PackedInt32Array = []
	var _yaw := 0.0
	var _pitch := 0.0
	var _last_ms := 0

	func setup(skel: Skeleton3D) -> void:
		for i in skel.get_bone_count():
			var n := skel.get_bone_name(i)
			if n == "yaw" or (n.begins_with("mech") and n.ends_with("_yaw")):
				yaw_bone = i
			elif n.begins_with("gun_") or (n.begins_with("mech") and n.ends_with("_pitch")):
				guns.append(i)
		_last_ms = Time.get_ticks_msec()

	func _target_point() -> Vector3:
		if target is Node3D:
			return (target as Node3D).global_position
		return target as Vector3

	## the bone turned about an axis given in the skeleton's space, on top of its rest, its parent's pose as now
	func _turn(skel: Skeleton3D, bone: int, axis_s: Vector3, ang: float) -> void:
		var rest_g := skel.get_bone_global_rest(bone)
		var a_local := (rest_g.basis.inverse() * axis_s).normalized()
		var q := skel.get_bone_rest(bone).basis.get_rotation_quaternion() * Quaternion(a_local, ang)
		skel.set_bone_pose_rotation(bone, q)

	func _process_modification_with_delta(delta: float) -> void:
		_step(delta)

	func _process_modification() -> void:
		var now := Time.get_ticks_msec()
		_step(clampf((now - _last_ms) / 1000.0, 0.0, 0.1))
		_last_ms = now

	func _step(delta: float) -> void:
		var skel := get_skeleton()
		if skel == null or yaw_bone < 0 or target == null:
			return
		var inv := skel.global_transform.affine_inverse()
		var p := inv * _target_point()
		var rest_y := skel.get_bone_global_rest(yaw_bone)
		var d := p - rest_y.origin
		# the model looks along +Z: the yaw about the skeleton's up
		var want_yaw := atan2(d.x, d.z)
		_yaw = _approach_angle(_yaw, want_yaw, speed * delta)
		_turn(skel, yaw_bone, Vector3.UP, _yaw)
		if guns.size():
			var g0 := skel.get_bone_global_rest(guns[0]).origin
			var dg := p - g0
			var want_pitch := atan2(dg.y, Vector2(dg.x, dg.z).length())
			_pitch = move_toward(_pitch, clampf(want_pitch, -0.45, 0.9), speed * delta)
			for g in guns:
				# about the rest's lateral axis (+X): the yaw above already turned it with the head; a turn about +X
				# by a positive angle takes +Z down, so the elevation goes in negated
				_turn(skel, g, Vector3.RIGHT, -_pitch)

	func _approach_angle(a: float, b: float, step: float) -> float:
		var d := wrapf(b - a, -PI, PI)
		return a + clampf(d, -step, step)
