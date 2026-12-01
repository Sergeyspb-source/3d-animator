extends SkeletonModifier3D
## The head (with the neck), and the eyes turned by a face clip's angle curves, on top of whatever the animation put on
## those bones. FaceCurvesPlayer makes it (a child of the Skeleton3D) when its clip has them and writes `angles` each
## frame. Curves, in degrees (the lip-sync line's and the face recording's signs): headYaw + = the head turns to the
## character's left, headPitch + = chin up (a nod is negative), headRoll + = the top of the head to the character's
## left shoulder; eyeYaw / eyePitch the same for the gaze, inside the head. No class_name: loaded by path beside the
## player (a project without this file keeps its faces without the turns).

## Curve name -> degrees; empty = no turn (the bones as the animation has them).
var angles: Dictionary = {}
## Share of the head's turn taken by the neck (the rest by the head; none when there is no neck bone).
var neck_share: float = 0.35

var _head: int = -1
var _neck: int = -1
var _eyes: PackedInt32Array = PackedInt32Array()
## The character's own axes in the skeleton's space (columns: its left, up, front), so a clip's turns follow the
## character whatever the skeleton node's rotation.
var _frame: Basis = Basis.IDENTITY
var _ready_for: Skeleton3D


func _process_modification_with_delta(_delta: float) -> void:
	var sk: Skeleton3D = get_skeleton()
	if sk == null or angles.is_empty():
		return
	if _ready_for != sk:
		_find_bones(sk)
	if _head < 0:
		return
	var h: Quaternion = _turn(angles.get(&"headPitch", 0.0), angles.get(&"headYaw", 0.0), angles.get(&"headRoll", 0.0))
	if _neck >= 0:
		_rotate(sk, _neck, Quaternion.IDENTITY.slerp(h, neck_share))
		_rotate(sk, _head, Quaternion.IDENTITY.slerp(h, 1.0 - neck_share))
	else:
		_rotate(sk, _head, h)
	if _eyes.is_empty() or not (angles.has(&"eyeYaw") or angles.has(&"eyePitch")):
		return
	# the gaze is inside the head: its turn carried by the head's own turn from its rest (animation and clip together)
	var head_now: Quaternion = sk.get_bone_global_pose(_head).basis.get_rotation_quaternion()
	var head_rest: Quaternion = sk.get_bone_global_rest(_head).basis.get_rotation_quaternion()
	var carry: Quaternion = head_now * head_rest.inverse()
	var g: Quaternion = carry * _turn(angles.get(&"eyePitch", 0.0), angles.get(&"eyeYaw", 0.0), 0.0) * carry.inverse()
	for e: int in _eyes:
		# the eye at its rest turn under the head now, then the gaze (an animation does not move the eyes)
		var p: int = sk.get_bone_parent(e)
		var pq: Quaternion = sk.get_bone_global_pose(p).basis.get_rotation_quaternion() if p >= 0 else Quaternion.IDENTITY
		var rest_g: Quaternion = carry * sk.get_bone_global_rest(e).basis.get_rotation_quaternion()
		sk.set_bone_pose_rotation(e, pq.inverse() * g * rest_g)


# A turn in the character's axes -> the skeleton's space: yaw about up, pitch about its left (- : chin up is the
# front tilted up), roll about its front (- : the top to its left).
func _turn(pitch: float, yaw: float, roll: float) -> Quaternion:
	var q := Quaternion(Vector3.UP, deg_to_rad(yaw)) * Quaternion(Vector3.RIGHT, deg_to_rad(-pitch)) \
			* Quaternion(Vector3.BACK, deg_to_rad(-roll))
	var f := Quaternion(_frame.orthonormalized())
	return f * q * f.inverse()


# Bone b turned by `d` (skeleton space) about its own origin, kept on its parent.
func _rotate(sk: Skeleton3D, b: int, d: Quaternion) -> void:
	var p: int = sk.get_bone_parent(b)
	var pq: Quaternion = sk.get_bone_global_pose(p).basis.get_rotation_quaternion() if p >= 0 else Quaternion.IDENTITY
	var gq: Quaternion = sk.get_bone_global_pose(b).basis.get_rotation_quaternion()
	sk.set_bone_pose_rotation(b, pq.inverse() * d * gq)


func _find_bones(sk: Skeleton3D) -> void:
	_ready_for = sk
	_head = _bone(sk, ["Head", "head"])
	_neck = _bone(sk, ["Neck", "neck"])
	_eyes = PackedInt32Array()
	var l: int = _bone(sk, ["LeftEye", "eye.L", "eye_L", "Eye_L", "EyeLeft"])
	var r: int = _bone(sk, ["RightEye", "eye.R", "eye_R", "Eye_R", "EyeRight"])
	for e: int in [l, r]:
		if e >= 0:
			_eyes.append(e)
	# the character's axes from its rest: up = hips to head, left = right eye (shoulder) to the left one
	_frame = Basis.IDENTITY
	var hips: int = _bone(sk, ["Hips", "hips", "pelvis", "Pelvis"])
	var a: int = l if l >= 0 and r >= 0 else _bone(sk, ["LeftShoulder", "LeftArm", "shoulder.L", "upper_arm.L"])
	var b: int = r if l >= 0 and r >= 0 else _bone(sk, ["RightShoulder", "RightArm", "shoulder.R", "upper_arm.R"])
	if _head >= 0 and hips >= 0 and a >= 0 and b >= 0:
		var up: Vector3 = (sk.get_bone_global_rest(_head).origin - sk.get_bone_global_rest(hips).origin).normalized()
		var left: Vector3 = sk.get_bone_global_rest(a).origin - sk.get_bone_global_rest(b).origin
		left = (left - up * left.dot(up)).normalized()
		if up.length() > 0.5 and left.length() > 0.5:
			_frame = Basis(left, up, left.cross(up))


# A bone by its name or a name's end after a prefix ("mixamorig:Head", "mixamorig_Head"); -1 when none.
static func _bone(sk: Skeleton3D, names: Array) -> int:
	for want: String in names:
		var i: int = sk.find_bone(want)
		if i >= 0:
			return i
	for i: int in sk.get_bone_count():
		var n: String = sk.get_bone_name(i)
		for want: String in names:
			if n.ends_with(":" + want) or n.ends_with("_" + want):
				return i
	return -1
