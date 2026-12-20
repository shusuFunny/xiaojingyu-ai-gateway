// 只有视频失败时才初始化画布。原图按 2K 坐标取中间 1856 列，桌面和屏幕留在原位。
// 三处柔边区域分别带动肩膀、发梢和尾鳍。两种渲染都按时间采样，慢设备不会累积偏移。
const bones = [
  [0.52, 0.48, 0.21, 0.12, 0, 2.2, 1.55],
  [0.35, 0.32, 0.15, 0.24, 1.8, 0.8, 1.9],
  [0.88, 0.61, 0.12, 0.17, 3.2, 3.8, 1.25],
];

function shaderDraw(gl, image) {
  const program = gl.createProgram();
  function attach(type, source) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(program, shader);
    gl.deleteShader(shader);
  }
  attach(gl.VERTEX_SHADER, `
    attribute vec2 point;
    varying vec2 uv;
    void main(){
      gl_Position = vec4(point, 0., 1.);
      uv = vec2(0.5 + point.x * 0.5, 0.5 - point.y * 0.5);
    }`);
  attach(gl.FRAGMENT_SHADER, `
    precision highp float;
    varying vec2 uv;
    uniform sampler2D photo;
    uniform vec4 zone[3];
    uniform vec2 offset[3];
    void main(){
      vec2 pos = uv;
      for(int i = 0; i < 3; i++){
        float r = length((uv - zone[i].xy) / zone[i].zw);
        pos -= (1. - smoothstep(0., 1., r)) * offset[i];
      }
      gl_FragColor = texture2D(photo, vec2((352. + pos.x * 1856.) / 2560., pos.y));
    }`);
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null;
  gl.useProgram(program);
  const buffer = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1,-1, 3,-1, -1,3]), gl.STATIC_DRAW);
  const point = gl.getAttribLocation(program, "point");
  gl.enableVertexAttribArray(point);
  gl.vertexAttribPointer(point, 2, gl.FLOAT, false, 0, 0);
  const texture = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, texture);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image);
  gl.uniform4fv(gl.getUniformLocation(program, "zone[0]"), bones.flatMap(b => b.slice(0, 4)));
  const offset = gl.getUniformLocation(program, "offset[0]");
  return {
    draw(shifts) {
      gl.uniform2fv(offset, shifts.flat());
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    },
    release() {
      gl.deleteTexture(texture);
      gl.deleteBuffer(buffer);
      gl.deleteProgram(program);
    },
  };
}

function flatDraw(canvas, image) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  const { width, height } = canvas;
  // 只在初始化时制作柔边贴片，不逐帧读写像素，也不移动整张桌子。
  const pieces = bones.map(([x, y, w, h]) => {
    const part = document.createElement("canvas");
    part.width = Math.round(2 * w * width);
    part.height = Math.round(2 * h * height);
    const left = Math.round((x - w) * width), top = Math.round((y - h) * height);
    const pen = part.getContext("2d");
    pen.drawImage(image, 352, 0, 1856, 1440, -left, -top, width, height);
    pen.scale(part.width, part.height);
    const mask = pen.createRadialGradient(.5, .5, 0, .5, .5, .5);
    mask.addColorStop(0, "black");
    mask.addColorStop(1, "transparent");
    pen.globalCompositeOperation = "destination-in";
    pen.fillStyle = mask;
    pen.fillRect(0, 0, 1, 1);
    return { part, left, top };
  });
  return {
    draw(shifts) {
      ctx.drawImage(image, 352, 0, 1856, 1440, 0, 0, width, height);
      pieces.forEach(({ part, left, top }, i) => {
        ctx.drawImage(part, left + shifts[i][0] * width, top + shifts[i][1] * height);
      });
    },
  };
}

export function startMotion(canvas, image) {
  const gl = canvas.getContext("webgl", { antialias: false, alpha: false });
  const renderer = gl ? shaderDraw(gl, image) : flatDraw(canvas, image);
  if (!renderer) return;
  let frame, last = -Infinity;
  function draw(now) {
    if (now - last >= 1000 / 24) {
      last = now;
      renderer.draw(bones.map(([, , , , dx, dy, rate]) => {
        const wave = Math.sin(now * rate / 1000);
        return [wave * dx / 1856, wave * dy / 1440];
      }));
    }
    frame = requestAnimationFrame(draw);
  }
  draw(performance.now());
  return () => {
    cancelAnimationFrame(frame);
    renderer.release?.();
  };
}
