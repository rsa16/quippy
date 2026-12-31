// Composite a premultiplied text layer onto the frame.

struct Quad {
    @location(0) bounds: vec4<f32>,
    // [u_max, v_max, opacity]
    @location(1) uv_opacity: vec3<f32>,
};

struct Varying {
    @builtin(position) position: vec4<f32>,
    @location(0) uv: vec2<f32>,
    @location(1) @interpolate(flat) opacity: f32,
};

@group(0) @binding(0) var layer: texture_2d<f32>;
@group(0) @binding(1) var layer_sampler: sampler;

@vertex
fn vs(@builtin(vertex_index) index: u32, quad: Quad) -> Varying {
    let corner = vec2<f32>(f32(index & 1u), f32(index >> 1u));
    var out: Varying;
    out.position = vec4<f32>(mix(quad.bounds.xy, quad.bounds.zw, corner), 0.0, 1.0);
    out.uv = corner * quad.uv_opacity.xy;
    out.opacity = quad.uv_opacity.z;
    return out;
}

@fragment
fn fs(in: Varying) -> @location(0) vec4<f32> {
    return textureSample(layer, layer_sampler, in.uv) * in.opacity;
}
