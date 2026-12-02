## Magic eyes (SF3D «Eyes → Magic»: blender_creature_eyes.py "kind": "magic"): glowing spheres in a skeleton's, a
## ghost's, a demon's sockets brought to life in Godot - the core's light and a soft halo fading to its edge, pulsing
## and flickering in the shader (no work on the CPU), and, if asked, one small light in the sockets (no shadow).
##
## The model's GLB carries meshes MagicEye_L/R (the core: its emissive picture, KHR_materials_emissive_strength) and
## MagicHalo_L/R (two see-through shells); the core's glTF extras "sf3d_magic" hold the settings (colour, strength,
## halo, pulse_speed Hz, pulse 0..1, flicker 0..1, light, light_energy, light_range in the eyes' spans, radius, bone). Without this script the
## GLB still glows (its emission) - with it the halo is soft and everything pulses.
##
## Use (the model in the scene tree first):
##     var eyes := SF3DMagicEyes.apply(model)              # null when the model has no magic eyes
##     var eyes := SF3DMagicEyes.apply(model, {"color": Color(1, 0.1, 0.05), "light": false, "phase": 1.3})
##     eyes.set_color(Color.GREEN); eyes.set_strength(8.0); eyes.set_lit(false)   # at run time (a spell, a death)
##     eyes.set_light(1.2, 2.0); eyes.set_halo(0.8); eyes.set_pulse(1.5, 0.5, 0.2)   # the light's energy and reach
##     (in the eyes' spans), the halo, the pulse (Hz, amount) and flicker
## Sliders for all of it (a test scene, a debug menu): SF3DMagicEyes.panel(func(): return eyes, environment, texts)
## Many skeletons: each gets its own phase (they do not pulse together) through instance uniforms - one material, one
## shader for all; the light is off unless asked (lights cost most: keep it for the near ones, eyes.set_lit(...)).
## The glow itself is the WorldEnvironment's: SF3DMagicEyes.glow(environment) sets what it needs (glow on, HDR
## threshold 1: only what shines past white blooms).
class_name SF3DMagicEyes
extends Node

const CORE_CODE := """
shader_type spatial;
render_mode unshaded, shadows_disabled;
uniform sampler2D tex : source_color, hint_default_white, filter_linear_mipmap, repeat_enable;
uniform vec4 tint : source_color = vec4(1.0);
uniform float strength = 6.0;
uniform float gain = 0.5;
uniform float pulse_speed = 0.6;
uniform float pulse = 0.25;
uniform float flicker = 0.1;
instance uniform float phase = 0.0;
float mg_hash(float x) { return fract(sin(x * 12.9898) * 43758.5453); }
float mg_k(float t) {
	float n0 = floor(t * 18.0);
	float f = t * 18.0 - n0;
	float nz = mix(mg_hash(n0 + phase * 7.0), mg_hash(n0 + 1.0 + phase * 7.0), f) * 2.0 - 1.0;
	return max(0.05, 1.0 + pulse * sin(TAU * pulse_speed * t + phase) + flicker * nz * 0.35);
}
void fragment() {
	ALBEDO = texture(tex, UV).rgb * tint.rgb * strength * gain * mg_k(TIME);
}
"""

const HALO_CODE := """
shader_type spatial;
render_mode unshaded, blend_add, depth_draw_never, cull_back, shadows_disabled;
uniform vec4 color : source_color = vec4(0.35, 0.75, 1.0, 1.0);
uniform float strength = 6.0;
uniform float amount = 0.5;
uniform float power = 2.2;
uniform float soft = 0.01;
uniform float pulse_speed = 0.6;
uniform float pulse = 0.25;
uniform float flicker = 0.1;
instance uniform float phase = 0.0;
uniform sampler2D depth_tex : hint_depth_texture, filter_nearest;
float mg_hash(float x) { return fract(sin(x * 12.9898) * 43758.5453); }
float mg_k(float t) {
	float n0 = floor(t * 18.0);
	float f = t * 18.0 - n0;
	float nz = mix(mg_hash(n0 + phase * 7.0), mg_hash(n0 + 1.0 + phase * 7.0), f) * 2.0 - 1.0;
	return max(0.05, 1.0 + pulse * sin(TAU * pulse_speed * t + phase) + flicker * nz * 0.35);
}
void fragment() {
	float f = pow(max(dot(normalize(NORMAL), normalize(VIEW)), 0.0), power);
	// (soft where it meets the bone: the scene's depth behind the shell, a fade over «soft» metres)
	float d = texture(depth_tex, SCREEN_UV).r;
	vec4 v = INV_PROJECTION_MATRIX * vec4(SCREEN_UV * 2.0 - 1.0, d, 1.0);
	float fade = clamp((-v.z / v.w + VERTEX.z) / max(soft, 1e-5), 0.0, 1.0);
	ALBEDO = color.rgb * min(strength, 10.0) * 0.25 * amount * f * fade * mg_k(TIME);
}
"""

static var _core_shader: Shader
static var _halo_shader: Shader

var cfg := {}
var cores: Array[MeshInstance3D] = []
var halos: Array[MeshInstance3D] = []
var core_mat: ShaderMaterial
var halo_mats: Array[ShaderMaterial] = []
var light: OmniLight3D
var phase := 0.0
var _made := Color.WHITE   # (the colour the core's picture was made with)


static func apply(root: Node, opts := {}) -> SF3DMagicEyes:
	var cs: Array[MeshInstance3D] = []
	var hs: Array[MeshInstance3D] = []
	for n in root.find_children("*", "MeshInstance3D", true, false):
		var nm := String(n.name)
		if nm.begins_with("MagicEye_"):
			cs.append(n)
		elif nm.begins_with("MagicHalo_"):
			hs.append(n)
	if cs.is_empty():
		return null
	var me := SF3DMagicEyes.new()
	me.name = "MagicEyes"
	me.cores = cs
	me.halos = hs
	me.cfg = _settings(cs[0], opts)
	me.phase = float(opts.get("phase", randf() * TAU))
	root.add_child(me)
	me._build()
	return me


## the WorldEnvironment's glow as the eyes want it: on, only what shines past white (HDR threshold 1)
static func glow(env: Environment, intensity := 0.8) -> void:
	env.glow_enabled = true
	env.glow_hdr_threshold = 1.0
	env.glow_hdr_scale = 2.0
	env.glow_intensity = intensity
	env.glow_strength = 1.0
	env.glow_bloom = 0.0
	env.glow_blend_mode = Environment.GLOW_BLEND_MODE_ADDITIVE
	for i in 7:   # (levels 1-4: a soft halo a few sockets wide, not a haze over the room)
		env.set_glow_level(i, [0.0, 1.0, 1.0, 0.8, 0.5, 0.0, 0.0][i])


static func _settings(core: MeshInstance3D, opts: Dictionary) -> Dictionary:
	var c := {"color": [0.35, 0.75, 1.0], "strength": 6.0, "halo": 0.6, "pulse_speed": 0.6, "pulse": 0.25, "flicker": 0.1,
		"light": false, "light_energy": 0.6, "light_range": 1.5, "radius": 0.0, "bone": "", "cut": false}
	var raw = null
	if core.has_meta("extras") and core.get_meta("extras") is Dictionary:   # (glTF extras, when an importer keeps them)
		raw = core.get_meta("extras").get("sf3d_magic", null)
	if raw == null and core.mesh and core.mesh.has_meta("extras") and core.mesh.get_meta("extras") is Dictionary:
		raw = core.mesh.get_meta("extras").get("sf3d_magic", null)
	var got = JSON.parse_string(raw) if raw is String else raw
	var m := core.get_active_material(0)
	if m is BaseMaterial3D:   # (Godot's glTF import drops a skinned node's extras: the material's own strength and name)
		c["strength"] = m.emission_energy_multiplier
		c.merge(_from_name(m.resource_name), true)
	if got is Dictionary:
		c.merge(got, true)
	for k in opts:
		c[k] = opts[k]
	return c


## the settings in the core material's name (blender_creature_eyes.py magic_tag):
## magic_eye_core__c<rrggbb>_p<pulse%>_s<speed%>_f<flicker%>_h<halo%>_l<0|1>_e<energy%>_r<range%>_k<cut 0|1>
static func _from_name(nm: String) -> Dictionary:
	var out := {}
	var i := nm.find("__")
	if i < 0:
		return out
	var keys := {"p": "pulse", "s": "pulse_speed", "f": "flicker", "h": "halo", "e": "light_energy", "r": "light_range"}
	for tok in nm.substr(i + 2).split("_", false):
		var k := tok.substr(0, 1)
		var v := tok.substr(1)
		if k == "c" and v.length() >= 6:
			var col := Color.html(v.substr(0, 6))
			out["color"] = [col.r, col.g, col.b]
		elif k == "l":
			out["light"] = v == "1"
		elif k == "k":
			out["cut"] = v == "1"
		elif keys.has(k) and v.is_valid_int():
			out[keys[k]] = int(v) / 100.0
	return out


func _col() -> Color:
	var v = cfg["color"]
	return v if v is Color else Color(float(v[0]), float(v[1]), float(v[2]))


func _build() -> void:
	if _core_shader == null:
		_core_shader = Shader.new()
		_core_shader.code = CORE_CODE
		_halo_shader = Shader.new()
		_halo_shader.code = HALO_CODE
	_made = _col()
	core_mat = ShaderMaterial.new()
	core_mat.shader = _core_shader
	var std := cores[0].get_active_material(0)
	if std is BaseMaterial3D and std.emission_texture:
		core_mat.set_shader_parameter("tex", std.emission_texture)
	for m in cores:
		for i in m.get_surface_override_material_count():
			m.set_surface_override_material(i, core_mat)
		m.set_instance_shader_parameter("phase", phase)
		m.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	for amount in [0.6, 0.4]:   # (the inner shell, the outer one)
		var hm := ShaderMaterial.new()
		hm.shader = _halo_shader
		hm.set_shader_parameter("amount", amount)
		halo_mats.append(hm)
	for m in halos:
		for i in m.get_surface_override_material_count():
			m.set_surface_override_material(i, halo_mats[mini(i, 1)])
		m.set_instance_shader_parameter("phase", phase)
		m.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	_apply_cfg()
	_dark_sockets(root_of())
	if cfg.get("light", false):
		set_lit(true)


func _apply_cfg() -> void:
	var c := _col()
	core_mat.set_shader_parameter("strength", float(cfg["strength"]))
	for m in [core_mat] + halo_mats:
		for k in ["pulse_speed", "pulse", "flicker"]:
			m.set_shader_parameter(k, float(cfg[k]))
	if not core_mat.get_shader_parameter("tex"):   # (no picture: the colour itself)
		core_mat.set_shader_parameter("tint", c)
	else:   # (the picture holds the colour it was made with: tinted by the ratio, white = as made)
		var m: Color = _made
		core_mat.set_shader_parameter("tint", Color(c.r / maxf(m.r, 0.05), c.g / maxf(m.g, 0.05), c.b / maxf(m.b, 0.05)))
	for hm in halo_mats:
		hm.set_shader_parameter("color", c)
		hm.set_shader_parameter("strength", float(cfg["strength"]))
		hm.set_shader_parameter("soft", _radius() * 0.4)
	for m in halos:
		m.visible = float(cfg["halo"]) > 0.0
	for i in halo_mats.size():
		halo_mats[i].set_shader_parameter("amount", [0.6, 0.4][i] * float(cfg["halo"]) / 0.6)
	if light:
		light.light_color = c
		light.omni_range = float(cfg["light_range"]) * _span()


## the colour at run time (the picture's own colour is tinted: white = as made)
func set_color(c: Color) -> void:
	cfg["color"] = c
	_apply_cfg()


func set_strength(s: float) -> void:
	cfg["strength"] = s
	_apply_cfg()


## the socket light's energy and reach (in the eyes' spans: the distance between them); on / off is set_lit
func set_light(energy: float, reach := -1.0) -> void:
	cfg["light_energy"] = energy
	if reach > 0.0:
		cfg["light_range"] = reach
	_apply_cfg()


func set_halo(amount: float) -> void:
	cfg["halo"] = amount
	_apply_cfg()


## the pulse: speed (times a second), amount (0..1) and the flicker (0..1)
func set_pulse(speed: float, amount := -1.0, flick := -1.0) -> void:
	cfg["pulse_speed"] = speed
	if amount >= 0.0:
		cfg["pulse"] = amount
	if flick >= 0.0:
		cfg["flicker"] = flick
	_apply_cfg()


## everything a panel set, put on (another model shown: a colour variant, the next skeleton)
func apply_over(over: Dictionary) -> void:
	for k in over:
		if k != "lit":
			cfg[k] = over[k]
	_apply_cfg()
	if over.has("lit"):
		set_lit(bool(over["lit"]))


## Sliders for the eyes and the scene's glow: brightness, halo, the light (on, energy, reach), pulse, flicker, the
## environment's glow. get_eyes: a Callable returning the controller shown now (it may change: a variant); texts: the
## labels {title, strength, halo, light, light_energy, light_range, pulse_speed, pulse, flicker, glow} (English
## without). What was moved is kept in the panel's meta "over": put it on a new model with apply_over.
static func panel(get_eyes: Callable, env: Environment = null, texts := {}) -> VBoxContainer:
	var box := VBoxContainer.new()
	box.name = "MagicEyesPanel"
	var over := {}
	box.set_meta("over", over)
	var t := func(k: String, en: String) -> String: return String(texts.get(k, en))
	var head := Label.new()
	head.text = t.call("title", "Magic eyes")
	box.add_child(head)
	var eyes0 = get_eyes.call()
	var c0: Dictionary = eyes0.cfg if eyes0 else {}
	var slider := func(key: String, label: String, lo: float, hi: float, step: float, val: float, set_fn: Callable) -> void:
		var l := Label.new()
		l.text = "%s: %s" % [label, snappedf(val, step)]
		box.add_child(l)
		var sl := HSlider.new()
		sl.name = "mg_" + key
		sl.min_value = lo
		sl.max_value = hi
		sl.step = step
		sl.value = val
		sl.custom_minimum_size = Vector2(220, 0)
		sl.value_changed.connect(func(v):
			l.text = "%s: %s" % [label, snappedf(v, step)]
			set_fn.call(v))
		box.add_child(sl)
	var on_eyes := func(key: String) -> Callable:
		return func(v):
			over[key] = v
			var e = get_eyes.call()
			if e:
				e.cfg[key] = v
				e._apply_cfg()
	slider.call("strength", t.call("strength", "Brightness"), 0.5, 16.0, 0.5, float(c0.get("strength", 6.0)), on_eyes.call("strength"))
	slider.call("halo", t.call("halo", "Halo"), 0.0, 1.5, 0.05, float(c0.get("halo", 0.6)), on_eyes.call("halo"))
	var lit := CheckBox.new()
	lit.text = t.call("light", "Light in the socket")
	lit.button_pressed = eyes0 != null and eyes0.light != null
	lit.toggled.connect(func(on):
		over["lit"] = on
		var e = get_eyes.call()
		if e:
			e.set_lit(on))
	box.add_child(lit)
	slider.call("light_energy", t.call("light_energy", "Light energy"), 0.0, 4.0, 0.05, float(c0.get("light_energy", 0.6)), on_eyes.call("light_energy"))
	slider.call("light_range", t.call("light_range", "Light reach"), 0.3, 5.0, 0.1, float(c0.get("light_range", 1.5)), on_eyes.call("light_range"))
	slider.call("pulse_speed", t.call("pulse_speed", "Pulse speed"), 0.0, 3.0, 0.05, float(c0.get("pulse_speed", 0.6)), on_eyes.call("pulse_speed"))
	slider.call("pulse", t.call("pulse", "Pulse amount"), 0.0, 1.0, 0.05, float(c0.get("pulse", 0.25)), on_eyes.call("pulse"))
	slider.call("flicker", t.call("flicker", "Flicker"), 0.0, 1.0, 0.05, float(c0.get("flicker", 0.1)), on_eyes.call("flicker"))
	if env:
		slider.call("glow", t.call("glow", "Scene glow"), 0.0, 2.0, 0.05, env.glow_intensity, func(v): env.glow_intensity = v)
	return box


## the small light in the sockets: one for both eyes, on the eyes' bone, no shadow
func set_lit(on: bool) -> void:
	if not on:
		if light:
			light.get_parent().queue_free()
			light = null
		return
	if light:
		return
	var skel := cores[0].get_node_or_null(cores[0].skeleton) as Skeleton3D
	var mid := Vector3.ZERO
	for m in cores:
		mid += m.global_transform * m.get_aabb().get_center()
	mid /= cores.size()
	if cfg.get("cut", false) and skel:   # (eyes behind a cut - a visor's slit, a painted eye: the light out in front of
		# the opening, on the model's forward (glTF +Z), lighting its edges - inside the cup it lit the cup's walls in flat
		# red sheets)
		mid += (skel.global_transform.basis.z).normalized() * _radius() * 2.5
	var holder: Node3D
	if skel:
		var bone := _bone(skel)
		var att := BoneAttachment3D.new()
		att.bone_name = skel.get_bone_name(bone)
		skel.add_child(att)
		holder = att
		var rest := skel.global_transform * skel.get_bone_global_rest(bone)
		mid = rest.affine_inverse() * mid
	else:
		holder = Node3D.new()
		cores[0].add_child(holder)
		mid = cores[0].global_transform.affine_inverse() * mid
	light = OmniLight3D.new()
	light.name = "MagicEyesLight"
	light.position = mid
	light.shadow_enabled = false
	light.light_bake_mode = Light3D.BAKE_DISABLED
	light.light_specular = 0.3
	light.light_color = _col()
	light.omni_range = float(cfg["light_range"]) * _span()
	light.omni_attenuation = 1.5
	holder.add_child(light)


func _radius() -> float:   # (the core's radius in the scene: the extras' or its mesh's box)
	var r := float(cfg.get("radius", 0.0))
	if r <= 0.0 and not cores.is_empty():
		r = cores[0].get_aabb().size.x * 0.5
	return maxf(r, 1e-4)


func _span() -> float:   # (the eyes' span: between the two cores, or 4 radii for one eye)
	if cores.size() >= 2:
		return maxf((cores[0].get_aabb().get_center() - cores[1].get_aabb().get_center()).length(), _radius() * 2.0)
	return _radius() * 4.0


func root_of() -> Node:   # (the model: the eyes' controller hangs under it)
	return get_parent() if get_parent() else cores[0].owner


## the cups behind cut eyes (EyeSocket_*): unlit, their own colour darkened - a deep hole round the glow, never lit
## up by the eyes' own light
func _dark_sockets(root: Node) -> void:
	if root == null:
		return
	for n in root.find_children("EyeSocket_*", "MeshInstance3D", true, false):
		var src := (n as MeshInstance3D).get_active_material(0)
		var m := StandardMaterial3D.new()
		m.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
		m.albedo_color = (src.albedo_color if src is BaseMaterial3D else Color(0.05, 0.04, 0.04)) * 0.35
		m.cull_mode = BaseMaterial3D.CULL_DISABLED
		(n as MeshInstance3D).material_override = m


func _bone(skel: Skeleton3D) -> int:   # (the eyes' bone: the extras' / the name's, else the one named «head»)
	var bone := skel.find_bone(String(cfg.get("bone", "")))
	if bone < 0:
		for b in skel.get_bone_count():
			if skel.get_bone_name(b).to_lower().ends_with("head"):
				bone = b
	return maxi(bone, 0)


## the eyes' middle in the world as the clip holds the head now (a camera's aim, a spell's origin)
func centre_now() -> Vector3:
	var mid := Vector3.ZERO
	for m in cores:   # (the cores' boxes: at rest, in the skeleton's frame)
		mid += m.global_transform * m.get_aabb().get_center()
	mid /= cores.size()
	var skel := cores[0].get_node_or_null(cores[0].skeleton) as Skeleton3D
	if skel == null:
		return mid
	var bone := _bone(skel)
	var rest := skel.global_transform * skel.get_bone_global_rest(bone)
	var now := skel.global_transform * skel.get_bone_global_pose(bone)
	return now * (rest.affine_inverse() * mid)


## the pulse as the shader has it (the light follows it; a game may use it for a sound, a spell)
func k_at(t: float) -> float:
	var n0 := floorf(t * 18.0)
	var f := t * 18.0 - n0
	var nz := lerpf(_hash(n0 + phase * 7.0), _hash(n0 + 1.0 + phase * 7.0), f) * 2.0 - 1.0
	return maxf(0.05, 1.0 + float(cfg["pulse"]) * sin(TAU * float(cfg["pulse_speed"]) * t + phase) + float(cfg["flicker"]) * nz * 0.35)


static func _hash(x: float) -> float:
	var s := sin(x * 12.9898) * 43758.5453
	return s - floorf(s)


func _process(_delta: float) -> void:
	if light:
		# (the shader's TIME: the light pulses with the eyes)
		light.light_energy = float(cfg["light_energy"]) * k_at(Time.get_ticks_msec() / 1000.0)
