// Each image is one quad sampling its texture, which holds premultiplied color.

struct Quad {
    @location(0) bounds: vec4<f32>,
    // Texture coordinates of the quad's corners.
    @location(1) uv: vec4<f32>,
    @location(2) opacity: f32,
};

struct Varying {
    @builtin(position) position: vec4<f32>,
    @location(0) uv: vec2<f32>,
    @location(1) @interpolate(flat) opacity: f32,
};

@group(0) @binding(0) var image: texture_2d<f32>;
@group(0) @binding(1) var image_sampler: sampler;

@vertex
fn vs(@builtin(vertex_index) index: u32, quad: Quad) -> Varying {
    let corner = vec2<bool>((index & 1u) != 0u, (index & 2u) != 0u);
    var out: Varying;
    out.position = vec4<f32>(select(quad.bounds.xy, quad.bounds.zw, corner), 0.0, 1.0);
    out.uv = select(quad.uv.xy, quad.uv.zw, corner);
    out.opacity = quad.opacity;
    return out;
}

@fragment
fn fs(in: Varying) -> @location(0) vec4<f32> {
    return textureSample(image, image_sampler, in.uv) * in.opacity;
}
