"use strict";

// Orthographic height field shared with the offline renderer in web/terrain.cjs.
function elevation(x, z) {
  const { sin, exp } = Math;
  const bump = (x) => exp(-x * x);
  const offset = sin(x * 9 - z * 5.3) * 0.013 + sin(x * 23 + z * 6.5) * 0.006;
  const y = z + offset;
  const p = x + sin(y * 8 + x * 12) * 0.009;
  const summit =
    0.59 *
    bump((p - 0.775 - 0.066 * (y - 0.24)) / 0.111) *
    bump((y - 0.24) / 0.206);
  const ridge =
    0.38 *
    bump((p - 0.628 + 0.13 * (y - 0.37)) / 0.093) *
    bump((y - 0.37) / 0.24);
  const far = 0.39 * bump((p - 1.02) / 0.128) * bump((y - 0.08) / 0.19);
  const ledge =
    0.38 *
    bump((p - 0.94 + 0.12 * (y - 0.54)) / 0.142) *
    bump((y - 0.54) / 0.24);
  const base =
    0.8 +
    0.357 * y -
    0.138 * sin(x * 5.7 - 2.19 * y + 2.9) * bump((p - 0.87) / 0.35);
  const rise = summit + ridge + far + ledge;
  const erosion =
    sin(p * 22 + y * 10 + 2 * sin(p * 7 - y * 8)) * 0.041 +
    sin(p * 40 - y * 18) * 0.017 +
    sin(p * 76 + sin(p * 10) * 3 + y * 25) * 0.007 +
    sin(p * 129 + y * 17) * 0.003;
  return (
    base -
    rise +
    erosion * (rise * 1.4 + 0.14) -
    0.07 * bump((p - 0.42 + y * 0.14) / 0.174) * bump((y - 0.72) / 0.22)
  );
}

// The image remains the default on devices without hardware rendering.
function createRelief(canvas) {
  const gl = canvas.getContext("webgl2", {
    alpha: true,
    antialias: true,
    depth: true,
    failIfMajorPerformanceCaveat: true,
  });
  if (!gl) return null;
  const program = gl.createProgram();
  function compile(type, source) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS))
      throw new Error(gl.getShaderInfoLog(shader));
    gl.attachShader(program, shader);
    gl.deleteShader(shader);
  }
  compile(
    gl.VERTEX_SHADER,
    `#version 300 es
    layout(location=0) in vec3 position;
    layout(location=1) in float slope;
    uniform float time;
    uniform float mobile;
    out vec3 field;
    out float light;
    void main(){
      float x=position.x, z=position.z;
      // Long waves move the ridges. Short waves travel across the foreground.
      float phase=12.0*x+z*6.0;
      float y=position.y + 0.017*sin(phase-time*0.63)
        + 0.007*cos(2.3*phase+time*0.89)
        + 0.009*sin(z*28.0-time*0.8+x*7.2);
      vec2 uv=mix(vec2(x,y),vec2((x-0.497)/0.547,(y-0.06)*0.97),mobile);
      field=vec3(x,y,z);
      light=slope;
      gl_Position=vec4(uv.x*2.0-1.0,1.0-uv.y*2.0,0.99-1.98*z,1.0);
    }`,
  );
  compile(
    gl.FRAGMENT_SHADER,
    `#version 300 es
    precision highp float;
    uniform float time;
    uniform float mobile;
    uniform float pixel;
    uniform vec2 pointer;
    in vec3 field;
    in float light;
    out vec4 color;
    float sq(float x){return x*x;}
    void main(){
      float x=field.x, y=field.y, z=field.z;
      float depth=mix(178.0,113.0,mobile)*z;
      float width=max(0.001,length(vec2(dFdx(depth),dFdy(depth)))*pixel);
      float distanceToLine=abs(fract(depth+0.5)-0.5);
      float major=1.0-step(0.5,mod(floor(depth+0.5),9.0));
      float lines=1.0-smoothstep(0.03,0.95+major*0.37,distanceToLine/width);
      lines=mix(lines,0.66,smoothstep(0.34,1.2,width));
      float sheen=0.5+0.5*cos(12.0*x+z*9.0+time*0.48);
      float rim=clamp(1.0-y+0.31*sheen,0.0,1.0);
      float brightness=clamp(0.23+0.53*light+0.17*sheen+0.2*rim,0.0,1.0);
      float softness=0.34+0.66*exp(-sq((z-0.32)/0.52));
      // Narrow moving bands and pinpoints ride the same geometry as the grid.
      float front=fract(0.2+time*0.087)*1.28-0.12;
      float focus=exp(-sq((x-front-0.11*z)/0.061));
      float hover=exp(-sq((x-pointer.x)/0.094)-sq((y-pointer.y)/0.153));
      float glint=exp(-sq((fract(46.0*x+0.07*floor(depth+0.5)-time*0.34)-0.5)*28.0));
      float glow=0.24*focus+0.29*hover;
      vec3 bed=vec3(0.024,0.084,0.077)+vec3(0.022,0.094,0.075)*(rim+glow)*light;
      vec3 wire=mix(vec3(0.055,0.27,0.23),vec3(0.80,1.0,0.83),sq(brightness));
      wire+=glow*vec3(0.84,1.0,0.90)+0.6*glint*major;
      float power=(0.33+0.54*brightness)*softness;
      vec3 ink=bed+wire*lines*power;
      color=vec4(ink,1.);
    }`,
  );
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS))
    throw new Error(gl.getProgramInfoLog(program));
  gl.useProgram(program);

  // One triangle strip per row with primitive restart. The depth test hides the far faces.
  const w = 357,
    h = 118,
    stride = w + 1;
  const vertices = new Float32Array(stride * (h + 1) * 4);
  const indices = new Uint16Array((stride * 2 + 1) * h);
  let i = 0;
  for (let k = 0; k <= h; k++) {
    for (let j = 0; j <= w; j++) {
      const x = 0.23 + (0.84 * j) / w,
        z = k / h,
        index = k * stride + j;
      const y = elevation(x, z),
        dx = (elevation(x + 0.001, z) - y) * 1000,
        dz = (elevation(x, z + 0.001) - y) * 1000;
      vertices.set(
        [
          x,
          y,
          z,
          Math.min(
            1,
            Math.max(
              0,
              0.17 - 0.11 * dx + 0.125 * dz + 0.12 * Math.sin(x * 13 + z * 15),
            ),
          ),
        ],
        4 * index,
      );
      if (k < h) {
        indices[i++] = index;
        indices[i++] = index + stride;
      }
    }
    if (k < h) indices[i++] = 0xffff;
  }
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, vertices, gl.STATIC_DRAW);
  gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, indices, gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 16, 0);
  gl.enableVertexAttribArray(1);
  gl.vertexAttribPointer(1, 1, gl.FLOAT, false, 16, 12);
  gl.enable(gl.DEPTH_TEST);
  const location = (name) => gl.getUniformLocation(program, name);
  const uniforms = ["time", "mobile", "pointer", "pixel"].map(location);
  return {
    resize(w, h, mobile) {
      const ratio = Math.min(
        devicePixelRatio,
        1.75,
        Math.sqrt(2200000 / (w * h)),
      );
      canvas.width = Math.round(w * ratio);
      canvas.height = Math.round(h * ratio);
      gl.viewport(0, 0, canvas.width, canvas.height);
      gl.uniform1f(uniforms[1], mobile ? 1 : 0);
      gl.uniform1f(uniforms[3], ratio);
    },
    draw(time, x, y) {
      gl.uniform1f(uniforms[0], time);
      gl.uniform2f(uniforms[2], x, y);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.drawElements(gl.TRIANGLE_STRIP, indices.length, gl.UNSIGNED_SHORT, 0);
    },
  };
}
