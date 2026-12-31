// Each shape is drawn as one quad. The fragment shader measures each pixel's
// distance from the rounded box in local units, then converts it to pixels for
// antialiasing. Corner radii stay in local units when x and y scales differ.

struct Varyings {
    @builtin(position) position: vec4<f32>,
    @location(0) @interpolate(flat) edges: vec4<f32>,
    @location(1) @interpolate(flat) scale: vec2<f32>,
    @location(2) @interpolate(flat) color: vec4<f32>,
    // Corner radius, inside-border width, and shadow blur, in local units.
    @location(3) @interpolate(flat) params: vec3<f32>,
};

@vertex
fn vs(
    @builtin(vertex_index) index: u32,
    @location(0) quad: vec4<f32>,
    @location(1) edges: vec4<f32>,
    @location(2) scale: vec2<f32>,
    @location(3) color: vec4<f32>,
    @location(4) params: vec3<f32>,
) -> Varyings {
    let corner = vec2<bool>((index & 1u) != 0u, (index & 2u) != 0u);
    let position = select(quad.xy, quad.zw, corner);
    return Varyings(vec4<f32>(position, 0.0, 1.0), edges, scale, color, params);
}

@fragment
fn fs(shape: Varyings) -> @location(0) vec4<f32> {
    let pixel = shape.position.xy;
    let radius = shape.params.x;
    let border = shape.params.y;
    let blur = shape.params.z;
    // Measure from the box edges so large coordinates retain precision near them.
    let q = max(shape.edges.xy - pixel, pixel - shape.edges.zw) / shape.scale + radius;
    let distance = length(max(q, vec2<f32>(0.0))) + min(max(q.x, q.y), 0.0) - radius;

    var normal = select(vec2<f32>(0.0, 1.0), vec2<f32>(1.0, 0.0), q.x > q.y);
    if (q.x > 0.0 && q.y > 0.0) {
        normal = normalize(q);
    }
    let pixels_per_unit = 1.0 / length(normal / shape.scale);

    var coverage = clamp(0.5 - distance * pixels_per_unit, 0.0, 1.0);
    if (blur > 0.0) {
        // Keep the shadow edge at least as soft as the antialiased shape edge.
        let reach = max(blur, 0.5 / pixels_per_unit);
        coverage = 1.0 - smoothstep(-reach, reach, distance);
    }
    if (border > 0.0) {
        // Subtract the inner area so only the border band remains.
        coverage -= clamp(0.5 - (distance + border) * pixels_per_unit, 0.0, 1.0);
    }

    return shape.color * coverage;
}
