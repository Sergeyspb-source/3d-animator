extends CharacterBody3D
## A capsule (0.35 m radius, 1.8 m tall) that walks along `way` (floor points) at 3 m/s with gravity, like a
## third-person hero would; cave_check.gd reads reached / walked / min_y / stuck.

var way: Array[Vector3] = []
var index := 0
var go := false
var done := false
var reached := false
var stuck := false
var walked := 0.0
var min_y := 1e9
var heading := Vector3.FORWARD
var blocker := ""   # what it stood against when it got stuck (body name, where, the surface's normal)
var _last := Vector3.ZERO
var _since := 0.0
var _mark := Vector3.ZERO


func _ready() -> void:
	var cs := CollisionShape3D.new()
	var cap := CapsuleShape3D.new()
	cap.radius = 0.35
	cap.height = 1.8
	cs.shape = cap
	cs.position = Vector3.UP * 0.9
	add_child(cs)
	var mi := MeshInstance3D.new()
	var cm := CapsuleMesh.new()
	cm.radius = 0.35
	cm.height = 1.8
	var m := StandardMaterial3D.new()
	m.albedo_color = Color(0.75, 0.2, 0.15)
	cm.material = m
	mi.mesh = cm
	mi.position = Vector3.UP * 0.9
	add_child(mi)
	floor_max_angle = deg_to_rad(46.0)
	floor_snap_length = 0.6
	_last = global_position
	_mark = global_position


func _physics_process(delta: float) -> void:
	velocity.y -= 9.8 * delta
	if go and not done:
		var target := way[index]
		var to := Vector3(target.x - global_position.x, 0, target.z - global_position.z)
		if to.length() < 0.9:
			index += 1
			if index >= way.size():
				done = true
				reached = true
		if not done:
			heading = heading.slerp(to.normalized(), 0.15).normalized() if to.length() > 0.01 else heading
			velocity.x = heading.x * 3.0
			velocity.z = heading.z * 3.0
		_since += delta
		if _since > 3.0:
			if global_position.distance_to(_mark) < 0.4:
				stuck = true
				done = true
				for i in get_slide_collision_count():
					var c := get_slide_collision(i)
					var who := c.get_collider() as Node
					blocker += "%s at %s n=%s; " % [who.get_parent().name + "/" + who.name if who else "?", c.get_position().snapped(Vector3.ONE * 0.01), c.get_normal().snapped(Vector3.ONE * 0.01)]
				blocker += "pos %s vel %s heading %s target %s" % [global_position.snapped(Vector3.ONE * 0.01), get_real_velocity().snapped(Vector3.ONE * 0.01), heading.snapped(Vector3.ONE * 0.01), way[min(index, way.size() - 1)].snapped(Vector3.ONE * 0.01)]
			_mark = global_position
			_since = 0.0
	else:
		velocity.x = 0
		velocity.z = 0
	move_and_slide()
	walked += Vector2(global_position.x - _last.x, global_position.z - _last.z).length()
	_last = global_position
	if go:
		min_y = minf(min_y, global_position.y)
