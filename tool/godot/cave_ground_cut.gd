class_name CaveGroundCut
extends RefCounted
## Cuts a ground mesh where a cave from SF3D opens (the sidecar <name>.cave.json, block «entrance»):
## every triangle whose projection along the ground plane's normal overlaps the opening's outline and that lies
## within cut_depth of the plane is removed. The hole is ragged by whole triangles; the cave's rock frame covers it
## up to «skirt» metres out (keep the ground's triangles near the mouth smaller than that).
##   var cut := CaveGroundCut.cut_mesh(ground_mesh, ground_node.global_transform, side, cave_node.global_transform)
##   ground_node.mesh = cut.mesh   # cut.removed = how many triangles went
## Also for a collision shape: CaveGroundCut.cut_faces(shape.get_faces(), ...) -> PackedVector3Array.


static func _v3(a: Array) -> Vector3:
	return Vector3(a[0], a[1], a[2])


## the opening in the plane's own 2D axes (u, w), and the plane, in world space
static func opening(side: Dictionary, cave_xform: Transform3D) -> Dictionary:
	var e: Dictionary = side.entrance
	var origin := cave_xform * _v3(e.point)
	var basis := cave_xform.basis
	var n := (basis * _v3(e.normal)).normalized()
	var u := (basis * _v3(e.u)).normalized()
	var w := (basis * _v3(e.w)).normalized()
	var poly := PackedVector2Array()
	for q in e.outline:
		var d := cave_xform * _v3(q) - origin
		poly.append(Vector2(d.dot(u), d.dot(w)))
	return {"o": origin, "n": n, "u": u, "w": w, "poly": poly, "depth": float(e.get("cut_depth", 3.0))}


static func _hits(op: Dictionary, a: Vector3, b: Vector3, c: Vector3) -> bool:
	var o: Vector3 = op.o
	var n: Vector3 = op.n
	var da := (a - o).dot(n)
	var db := (b - o).dot(n)
	var dc := (c - o).dot(n)
	var depth: float = op.depth
	if minf(da, minf(db, dc)) > depth or maxf(da, maxf(db, dc)) < -depth:
		return false
	var u: Vector3 = op.u
	var w: Vector3 = op.w
	var tri := PackedVector2Array([Vector2((a - o).dot(u), (a - o).dot(w)), Vector2((b - o).dot(u), (b - o).dot(w)),
		Vector2((c - o).dot(u), (c - o).dot(w))])
	if Geometry2D.is_polygon_clockwise(tri):
		tri.reverse()
	return not Geometry2D.intersect_polygons(tri, op.poly).is_empty()


## a copy of the mesh without the triangles over the opening (surfaces, materials, other arrays kept)
static func cut_mesh(mesh: Mesh, mesh_xform: Transform3D, side: Dictionary, cave_xform: Transform3D) -> Dictionary:
	var op := opening(side, cave_xform)
	var out := ArrayMesh.new()
	var removed := 0
	for s in mesh.get_surface_count():
		var arrays: Array = mesh.surface_get_arrays(s)
		var verts: PackedVector3Array = arrays[Mesh.ARRAY_VERTEX]
		var idx: PackedInt32Array = arrays[Mesh.ARRAY_INDEX] if arrays[Mesh.ARRAY_INDEX] != null else PackedInt32Array()
		if idx.is_empty():
			for i in verts.size():
				idx.append(i)
		var keep := PackedInt32Array()
		for t in idx.size() / 3:
			var a := mesh_xform * verts[idx[t * 3]]
			var b := mesh_xform * verts[idx[t * 3 + 1]]
			var c := mesh_xform * verts[idx[t * 3 + 2]]
			if _hits(op, a, b, c):
				removed += 1
			else:
				keep.append_array([idx[t * 3], idx[t * 3 + 1], idx[t * 3 + 2]])
		arrays[Mesh.ARRAY_INDEX] = keep
		out.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
		out.surface_set_material(s, mesh.surface_get_material(s))
	return {"mesh": out, "removed": removed}


## the same for a triangle soup (ConcavePolygonShape3D.get_faces()), positions in shape space
static func cut_faces(faces: PackedVector3Array, shape_xform: Transform3D, side: Dictionary, cave_xform: Transform3D) -> PackedVector3Array:
	var op := opening(side, cave_xform)
	var out := PackedVector3Array()
	for t in faces.size() / 3:
		if not _hits(op, shape_xform * faces[t * 3], shape_xform * faces[t * 3 + 1], shape_xform * faces[t * 3 + 2]):
			out.append_array([faces[t * 3], faces[t * 3 + 1], faces[t * 3 + 2]])
	return out
