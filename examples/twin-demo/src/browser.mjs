/** @file 用不访问业务网站的 Chrome 页面验证渲染和视频生命周期。 */
import puppeteer from 'puppeteer-core';
import {readFileSync, writeFileSync} from 'node:fs';

const [request, report] = process.argv.slice(2);
const {version, run_id, input, case: scenario} = JSON.parse(readFileSync(request));
const paths = new Map([
  ['/three.module.js', 'node_modules/three/build/three.module.js'],
  ['/three.core.js', 'node_modules/three/build/three.core.js'],
  ['/loaders/GLTFLoader.js', 'node_modules/three/examples/jsm/loaders/GLTFLoader.js'],
  ['/utils/BufferGeometryUtils.js', 'node_modules/three/examples/jsm/utils/BufferGeometryUtils.js']
]);
const browser = await puppeteer.launch({
  executablePath:process.env.CHROME_BIN || '/usr/bin/google-chrome',
  headless:true, args:['--enable-unsafe-swiftshader']
});
try {
  const page = await browser.newPage();
  await page.setRequestInterception(true);
  page.on('request', req => {
    const {origin, pathname} = new URL(req.url());
    if (req.url().startsWith('data:')) return req.continue();
    if (origin !== 'https://twin.invalid') return req.abort();
    if (pathname === '/') return req.respond({contentType:'text/html', body:
      '<script type="importmap">{"imports":{"three":"/three.module.js"}}</script>'});
    if (!paths.has(pathname)) return req.abort();
    return req.respond({contentType:'text/javascript',body:readFileSync(paths.get(pathname))});
  });
  await page.goto('https://twin.invalid/');
  const observations = await page.evaluate(async (model, cycles) => {
    const THREE = await import('three');
    const {GLTFLoader} = await import('/loaders/GLTFLoader.js');
    const renderer = new THREE.WebGLRenderer({preserveDrawingBuffer:true});
    renderer.setSize(160, 120);
    const camera = new THREE.PerspectiveCamera(60, 4/3, 0.1, 20);
    camera.position.z = 3;
    const canvas = renderer.domElement;
    const stream = canvas.captureStream(15);
    const sender = new RTCPeerConnection({iceServers:[]});
    const receiver = new RTCPeerConnection({iceServers:[]});
    const video = document.createElement('video');
    video.muted = true;
    receiver.ontrack = event => { video.srcObject = event.streams[0]; };
    sender.addTrack(stream.getVideoTracks()[0], stream);
    const negotiate = async (from, to, description) => {
      const gathered = new Promise(resolve => {
        from.onicecandidate = event => { if (!event.candidate) resolve(); };
      });
      await from.setLocalDescription(description);
      await gathered;
      await to.setRemoteDescription(from.localDescription);
    };
    await negotiate(sender, receiver, await sender.createOffer());
    await negotiate(receiver, sender, await receiver.createAnswer());
    const frame = new Promise(resolve => video.requestVideoFrameCallback(() => resolve(video.videoWidth)));
    const playback = video.play();
    let texturedCycles = 0, maxGeometries = 0, maxTextures = 0, frames = 0, slowest = 0;
    for (let i=0; i<cycles; i++) {
      const {scene} = await new GLTFLoader().parseAsync(model, '');
      const texture = new THREE.DataTexture(new Uint8Array([0, 180, 220, 255]), 1, 1);
      texture.needsUpdate = true;
      scene.traverse(obj => { if (obj.isMesh) obj.material.map = texture; });
      scene.add(new THREE.AmbientLight(0xffffff, 2));
      for (let n=0; n<12; n++) {
        const start = performance.now();
        await new Promise(resolve => requestAnimationFrame(resolve));
        scene.rotation.y += 0.01;
        renderer.render(scene, camera);
        if (renderer.info.render.triangles > 0) frames++;
        slowest = Math.max(slowest, performance.now()-start);
      }
      if (renderer.info.memory.geometries > 0 && renderer.info.memory.textures > 0) texturedCycles++;
      scene.traverse(obj => {
        obj.geometry?.dispose();
        for (const mat of [obj.material].flat().filter(Boolean)) {
          for (const property of Object.values(mat)) if (property?.isTexture) property.dispose();
          mat.dispose();
        }
      });
      scene.clear();
      renderer.renderLists.dispose();
      maxGeometries = Math.max(maxGeometries, renderer.info.memory.geometries);
      maxTextures = Math.max(maxTextures, renderer.info.memory.textures);
    }
    await playback;
    const width = await frame;
    const tracks = [...stream.getTracks(), ...video.srcObject.getTracks()];
    video.pause();
    video.srcObject = null;
    tracks.forEach(track => track.stop());
    sender.close();
    receiver.close();
    renderer.dispose();
    renderer.forceContextLoss();
    return {frames, width, slowest, texturedCycles, maxGeometries, maxTextures,
      closed: [sender,receiver].every(peer=>peer.signalingState==='closed'),
      stopped:tracks.every(track=>track.readyState==='ended')};
  }, readFileSync('assets/fixture.gltf','utf8'), input.cycles);
  writeFileSync(report, JSON.stringify({version,run_id,case:scenario,observations}));
} finally {
  await browser.close();
}
