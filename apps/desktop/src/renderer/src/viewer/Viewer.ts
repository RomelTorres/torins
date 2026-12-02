// The 3D view: orbit / dollhouse, first-person walking, level cut-away, selection.
// Model coordinates (house.json): x east, y north, z up. glTF / three: x, y up, z = -north.
import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { KTX2Loader } from "three/examples/jsm/loaders/KTX2Loader.js";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { PointerLockControls } from "three/examples/jsm/controls/PointerLockControls.js";
import type { House } from "@torins/schema";
import { applyMaterial, type TexSet } from "./materials";
import { WebGLPathTracer } from "three-gpu-pathtracer";
import { HDRLoader } from "three/examples/jsm/loaders/HDRLoader.js";
import { EffectComposer } from "three/examples/jsm/postprocessing/EffectComposer.js";
import { RenderPass } from "three/examples/jsm/postprocessing/RenderPass.js";
import { GTAOPass } from "three/examples/jsm/postprocessing/GTAOPass.js";
import { OutputPass } from "three/examples/jsm/postprocessing/OutputPass.js";

/** KTX2Loader with its transcoding workers loaded from basis/ktx2-worker.js (made at build time)
 * instead of a blob: a blob worker inherits the page's Content-Security-Policy, and the
 * transcoder's Emscripten glue needs eval, which the page does not allow. */
class FileWorkerKTX2Loader extends KTX2Loader {
  override init(): Promise<void> {
    const self = this as unknown as {
      transcoderPending?: Promise<void>;
      transcoderBinary: ArrayBuffer;
      workerConfig: unknown;
      workerPool: { setWorkerCreator(fn: () => Worker): void };
    };
    self.transcoderPending ??= new THREE.FileLoader().setResponseType("arraybuffer").loadAsync("./basis/basis_transcoder.wasm").then((bin) => {
      self.transcoderBinary = bin as ArrayBuffer;
      self.workerPool.setWorkerCreator(() => {
        const worker = new Worker("./basis/ktx2-worker.js");
        const transcoderBinary = self.transcoderBinary.slice(0);
        worker.postMessage({ type: "init", config: self.workerConfig, transcoderBinary }, [transcoderBinary]);
        return worker;
      });
    });
    return self.transcoderPending;
  }
}

type Maps = { color: string; normal: string; rough: string };
/** files: the JPGs; gpu: the same maps GPU-compressed (KTX2), once they exist; dir: the material's folder */
type AssetFiles = { files: Maps; gpu?: Maps; dir?: string; size_m: [number, number]; avg?: string } | null;
/** Where the viewer gets real materials and skies (the core finds or downloads them; main reads files). */
export interface AssetSource {
  local(ids: string[]): Promise<Record<string, AssetFiles>>;
  models(ids: string[]): Promise<Record<string, { gltf: string; files: Record<string, string> } | null>>;
  sky(id?: string): Promise<{ id: string; file: string | null; paint_base: AssetFiles }>;
  read(path: string): Promise<ArrayBuffer>;
  /** compress the maps of a material without KTX2 yet, for next time */
  compress?(dir: string): void;
}

export type V3 = [number, number, number];
export const toModel = (v: THREE.Vector3): V3 => [v.x, -v.z, v.y];
export const fromModel = ([x, y, z]: V3) => new THREE.Vector3(x, z, -y);

export interface Pick {
  kind: string;
  id: string;
  level: string | null;
  point: V3;
  normal: V3;
}

export interface ViewerEvents {
  select(pick: Pick | null): void;
  mode(mode: "orbit" | "walk", locked: boolean): void;
  /** a measurement changed (model coordinates, metres); null when it was cleared */
  measure?(m: Measurement | null): void;
}

export interface Measurement {
  /** the points clicked so far (one or two) */
  points: V3[];
  /** straight-line distance, and its parts: across the ground and up */
  distance?: number;
  horizontal?: number;
  vertical?: number;
  /** what the points are on ("wall w3", "floor of Kitchen"…: kind and id) */
  on: { kind: string; id: string }[];
}

export type ViewName = "top" | "front" | "back" | "left" | "right";

const EYE = 1.6, RADIUS = 0.28, STEP = 0.45, SPEED = 1.6;
const SOLID = new Set(["wall", "furniture", "railing", "window", "panel", "door"]);
const WALKABLE = new Set(["floor", "stair", "ground"]);

const OUTLINE = new THREE.LineBasicMaterial({ color: 0xff8a3d, depthTest: false, transparent: true, opacity: 0.95 });

/** A sky dome: pale at the horizon, bluer overhead, so the house does not float in one flat colour. */
function sky(): THREE.Mesh {
  const mat = new THREE.ShaderMaterial({
    side: THREE.BackSide,
    depthWrite: false,
    fog: false,
    uniforms: { top: { value: new THREE.Color("#7fb2e0") }, horizon: { value: new THREE.Color("#dce8f0") } },
    vertexShader: "varying vec3 d; void main() { d = normalize(position); gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
    fragmentShader:
      "uniform vec3 top; uniform vec3 horizon; varying vec3 d; void main() { float h = clamp(d.y, 0.0, 1.0); gl_FragColor = vec4(mix(horizon, top, pow(h, 0.55)), 1.0);\n#include <colorspace_fragment>\n}",
  });
  const m = new THREE.Mesh(new THREE.SphereGeometry(400, 24, 12), mat);
  m.renderOrder = -1;
  m.frustumCulled = false;
  return m;
}

function hgOf(o: THREE.Object3D | null): THREE.Object3D | null {
  while (o) {
    if (o.userData?.hg_kind) return o;
    o = o.parent;
  }
  return null;
}

function isVisible(o: THREE.Object3D | null): boolean {
  while (o) {
    if (!o.visible) return false;
    o = o.parent;
  }
  return true;
}

/** The GPU's name as WebGL reports it ("" if it does not). */
function gpuName(r: THREE.WebGLRenderer): string {
  try {
    const gl = r.getContext();
    const ext = gl.getExtension("WEBGL_debug_renderer_info");
    return String(gl.getParameter(ext ? ext.UNMASKED_RENDERER_WEBGL : gl.RENDERER) ?? "");
  } catch {
    return "";
  }
}

export class Viewer {
  /** Rendering without a GPU: cheaper frames. */
  readonly software: boolean;
  readonly renderer: THREE.WebGLRenderer;
  readonly scene = new THREE.Scene();
  readonly camera = new THREE.PerspectiveCamera(60, 1, 0.05, 500);
  private orbit: OrbitControls;
  private walk: PointerLockControls;
  private loader = new GLTFLoader();
  private root: THREE.Object3D | null = null;
  private house: House | null = null;
  private levels = new Map<string, number>();
  private ray = new THREE.Raycaster();
  private highlight = new THREE.Group(); // the selected element's edges, drawn over everything
  private selected: THREE.Object3D | null = null;
  private keys = new Set<string>();
  private feetY = 0;
  private fallV = 0;
  private eyeY: number | null = null; // smoothed eye height: steps feel like steps, not jumps
  private clock = new THREE.Clock();
  private downAt: [number, number] | null = null;
  private ro: ResizeObserver;
  private disposed = false;
  private fly: { p0: THREE.Vector3; p1: THREE.Vector3; t0: THREE.Vector3; t1: THREE.Vector3; t: number } | null = null;
  private flashes: { box: THREE.BoxHelper; node: THREE.Object3D; until: number }[] = [];
  private composer: EffectComposer;
  private gtao: GTAOPass;
  private dome: THREE.Mesh;
  private hemi: THREE.HemisphereLight;
  private headlamp: THREE.PointLight;
  private assets: AssetSource | null = null;
  private texCache = new Map<string, Promise<TexSet | null>>();
  private texReady = new Map<string, TexSet | null>();
  private paintBase: TexSet | null = null;
  private skyId: string | null = null;
  private modelCache = new Map<string, Promise<THREE.Object3D | null>>();
  /** baked lighting in use: the lightmap, and the lit copies of the materials it is on */
  private lightmap: THREE.DataTexture | null = null;
  private litCopies = new Map<THREE.Material, THREE.MeshStandardMaterial>();
  baked = false;
  /** where the scanned materials and the sky in view come from (shown as a credit) */
  private sources = new Set<string>();
  onSources: ((s: string[]) => void) | null = null;
  private source(id: string): void {
    const name = id.startsWith("ambientcg:") ? "ambientCG" : "Poly Haven";
    if (!this.sources.has(name)) {
      this.sources.add(name);
      this.onSources?.([...this.sources]);
    }
  }
  private tracer: WebGLPathTracer | null = null;
  private tracerScene = 0; // bumped when the model changes during a photo
  private skyEquirect: THREE.Texture | null = null; // the sky as loaded: what the path tracer lights with
  private skyPmrem: THREE.Texture | null = null;
  showRoof = true;
  showFurniture = true;
  cutLevel = "";
  walking = false;

  constructor(private host: HTMLElement, private events: ViewerEvents) {
    const r = (this.renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true }));
    r.setPixelRatio(Math.min(devicePixelRatio, 2));
    r.toneMapping = THREE.AgXToneMapping; // what Blender uses, so the stills match
    r.toneMappingExposure = 1.1;
    r.shadowMap.enabled = true;
    r.shadowMap.type = THREE.PCFSoftShadowMap;
    host.appendChild(r.domElement);

    this.scene.background = new THREE.Color("#dce8f0");
    this.scene.fog = new THREE.Fog("#dce8f0", 60, 160);
    this.scene.add((this.dome = sky()));
    this.camera.position.set(-14, 12, 14);
    this.scene.add((this.hemi = new THREE.HemisphereLight("#eaf3ff", "#7a6550", 1.9)));
    const sun = new THREE.DirectionalLight("#fff4e2", 2.6);
    sun.position.set(-12, 25, 18);
    sun.castShadow = true;
    sun.shadow.mapSize.set(2048, 2048);
    Object.assign(sun.shadow.camera, { left: -20, right: 20, top: 20, bottom: -20, near: 1, far: 80 });
    sun.shadow.bias = -0.0005;
    this.scene.add(sun);
    this.camera.add((this.headlamp = new THREE.PointLight("#fff1dd", 6, 10, 1.0))); // headlamp: lights interiors
    this.scene.add(this.camera);
    this.highlight.visible = false;
    this.scene.add(this.highlight);

    this.orbit = new OrbitControls(this.camera, r.domElement);
    this.orbit.enableDamping = true;
    this.orbit.maxPolarAngle = Math.PI * 0.495;
    this.orbit.addEventListener("change", () => this.tracer?.updateCamera());
    this.walk = new PointerLockControls(this.camera, r.domElement);
    this.walk.addEventListener("lock", () => this.events.mode("walk", true));
    this.walk.addEventListener("unlock", () => this.events.mode(this.walking ? "walk" : "orbit", false));

    // ambient occlusion: contact shadows in corners and under things, then tone mapping
    this.composer = new EffectComposer(r);
    this.composer.addPass(new RenderPass(this.scene, this.camera));
    this.gtao = new GTAOPass(this.scene, this.camera, 2, 2);
    this.gtao.updateGtaoMaterial({ radius: 0.5, distanceExponent: 1.5, thickness: 1.0, scale: 1.0, samples: 12 });
    this.gtao.blendIntensity = 0.9;
    this.composer.addPass(this.gtao);
    this.composer.addPass(new OutputPass());
    // Without a GPU (a software renderer: CI runners, some virtual machines) every frame is costly:
    // no ambient occlusion and one pixel per CSS pixel keep the window responsive.
    this.software = /swiftshader|llvmpipe|softpipe|basic render|microsoft basic|warp/i.test(gpuName(r));
    if (this.software) {
      this.gtao.enabled = false;
      r.setPixelRatio(1);
      this.composer.setPixelRatio(1);
    }

    this.ro = new ResizeObserver(() => this.resize());
    this.ro.observe(host);
    this.resize();
    r.domElement.addEventListener("pointerdown", this.onDown);
    r.domElement.addEventListener("pointerup", this.onUp);
    r.domElement.addEventListener("dblclick", this.onDbl);
    addEventListener("keydown", this.onKey);
    addEventListener("keyup", this.onKeyUp);
    // Draw on demand: interaction and every call into the viewer wake it; idle, it redraws
    // twice a second (for anything that changes without telling it, such as late textures).
    for (const ev of ["pointerdown", "pointermove", "pointerup", "wheel"] as const) r.domElement.addEventListener(ev, () => this.wake(), { passive: true });
    for (const k of Object.getOwnPropertyNames(Viewer.prototype)) {
      const d = Object.getOwnPropertyDescriptor(Viewer.prototype, k);
      if (k === "constructor" || k === "frame" || k === "wake" || typeof d?.value !== "function") continue;
      const f = d.value as (...a: unknown[]) => unknown;
      (this as unknown as Record<string, unknown>)[k] = (...a: unknown[]) => {
        this.wake();
        return f.apply(this, a);
      };
    }
    THREE.DefaultLoadingManager.onLoad = () => this.wake();
    r.setAnimationLoop(() => this.frame());
  }

  private wakeUntil = 0;
  private lastDraw = 0;
  private lastPos = new THREE.Vector3(NaN, 0, 0);
  private lastQuat = new THREE.Quaternion();

  /** Draw every frame for the next `ms` (then idle). */
  wake(ms = 1500): void {
    this.wakeUntil = Math.max(this.wakeUntil, performance.now() + ms);
  }

  dispose(): void {
    this.disposed = true;
    this.renderer.setAnimationLoop(null);
    this.ro.disconnect();
    removeEventListener("keydown", this.onKey);
    removeEventListener("keyup", this.onKeyUp);
    this.walk.unlock();
    this.tracer?.dispose();
    this.ktx2?.dispose();
    this.renderer.dispose();
    this.renderer.domElement.remove();
  }

  private resize(): void {
    const w = this.host.clientWidth || 1, h = this.host.clientHeight || 1;
    this.renderer.setSize(w, h);
    this.composer?.setSize(w, h);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }

  // ------------------------------------------------------------------ model
  async load(house: House, glb: ArrayBuffer, frame = false): Promise<void> {
    const gltf = await this.loader.parseAsync(glb, "");
    if (this.disposed) return;
    const keep = this.selected ? { kind: this.selected.userData.hg_kind, id: this.selected.userData.hg_id } : null;
    if (this.root) {
      this.scene.remove(this.root);
      this.root.traverse((o) => (o as THREE.Mesh).geometry?.dispose());
    }
    for (const f of this.flashes) this.scene.remove(f.box);
    this.flashes = [];
    this.house = house;
    this.root = gltf.scene;
    if (this.baked) this.setBaked(false); // loadBaked sets it again after this load
    const seen = new Set<THREE.Material>();
    this.root.traverse((o) => {
      const m = o as THREE.Mesh;
      if (!m.isMesh) return;
      const k = hgOf(o)?.userData.hg_kind;
      m.castShadow = !["ground", "window"].includes(k);
      m.receiveShadow = true;
      for (const mat of ([] as THREE.Material[]).concat(m.material)) {
        if (!seen.has(mat)) {
          seen.add(mat);
          this.applyMat(mat as THREE.MeshStandardMaterial);
        }
      }
    });
    void this.texturize();
    void this.furnish();
    this.scene.add(this.root);
    this.levels.clear();
    for (const l of house.levels) this.levels.set(l.id, l.elevation ?? 0);
    if (frame) this.frameAll();
    this.applyVisibility();
    if (keep) this.reselect(keep.kind, keep.id);
    if (this.tracer) void this.photoScene();
  }

  // ------------------------------------------------------------------ photo mode (path traced)
  get photoOn(): boolean {
    return !!this.tracer;
  }

  /** Samples so far (a picture gets clean around 100-300). */
  get photoSamples(): number {
    return Math.floor(this.tracer?.samples ?? 0);
  }

  /** Path-trace the current view: light bounces, soft shadows, true reflections. Moving the camera starts it again. */
  async startPhoto(): Promise<void> {
    if (this.tracer) return;
    if (this.walking) this.stopWalk();
    const pt = new WebGLPathTracer(this.renderer);
    pt.tiles.set(2, 2);
    pt.bounces = 6;
    pt.transmissiveBounces = 4;
    pt.filterGlossyFactor = 0.5;
    pt.minSamples = 1;
    pt.renderDelay = 0;
    pt.fadeDuration = 300;
    pt.dynamicLowRes = true;
    this.tracer = pt;
    this.highlight.visible = false;
    this.headlamp.visible = false; // a photo is lit by the sky and the sun only
    await this.photoScene();
  }

  private async photoScene(): Promise<void> {
    const pt = this.tracer;
    if (!pt) return;
    const n = ++this.tracerScene;
    for (const f of this.flashes) this.scene.remove(f.box);
    this.flashes = [];
    this.highlight.visible = false;
    // the tracer samples the sky as it was loaded (it cannot read the viewer's prefiltered one)
    if (this.skyEquirect) this.scene.environment = this.skyEquirect;
    await new Promise((r) => setTimeout(r, 0)); // let the "preparing" note show
    if (n !== this.tracerScene || this.tracer !== pt) return;
    pt.setScene(this.scene, this.camera); // a house's BVH builds in well under a second; no worker needed
    pt.reset();
  }

  stopPhoto(): void {
    this.tracer?.dispose();
    this.tracer = null;
    if (this.skyPmrem) this.scene.environment = this.skyPmrem;
    this.headlamp.visible = true;
    this.highlight.visible = !!this.selected;
  }

  /** The camera in plan metres (z up), for a final render of this view. */
  get planCamera(): { position: number[]; target: number[]; fov_deg: number } {
    const p = this.camera.position, d = this.camera.getWorldDirection(new THREE.Vector3());
    const t = this.walking ? p.clone().add(d) : this.orbit.target;
    return { position: [p.x, -p.z, p.y], target: [t.x, -t.z, t.y], fov_deg: this.camera.fov };
  }

  /** The picture as PNG bytes (the path-traced one in photo mode). */
  async picture(): Promise<Blob> {
    if (!this.tracer) this.composer.render();
    return await new Promise((ok, no) => this.renderer.domElement.toBlob((b) => (b ? ok(b) : no(new Error("no picture"))), "image/png"));
  }

  // ------------------------------------------------------------------ real materials and the sky
  private applyMat(mat: THREE.MeshStandardMaterial): void {
    applyMaterial(mat, this.house?.materials ?? {}, (id) => this.texReady.get(id) ?? null, this.paintBase);
  }

  private reapply(): void {
    const seen = new Set<THREE.Material>();
    this.root?.traverse((o) => {
      const m = o as THREE.Mesh;
      if (!m.isMesh) return;
      for (const mat of ([] as THREE.Material[]).concat(m.material)) if (!seen.has(mat) && seen.add(mat)) this.applyMat(mat as THREE.MeshStandardMaterial);
    });
  }

  private ktx2: KTX2Loader | null = null;
  /** A KTX2 map: transcoded to the GPU's own compressed format, so it stays small in video memory. */
  private async compressedTexture(path: string, srgb: boolean): Promise<THREE.Texture> {
    this.ktx2 ??= new FileWorkerKTX2Loader().detectSupport(this.renderer);
    const buf = await this.assets!.read(path);
    const t = await new Promise<THREE.Texture>((ok, bad) => {
      const late = setTimeout(() => bad(new Error("KTX2 transcoding did not finish in 20 s")), 20000);
      this.ktx2!.parse(buf, (tex) => (clearTimeout(late), ok(tex)), (e) => (clearTimeout(late), bad(e)));
    });
    t.colorSpace = srgb ? THREE.SRGBColorSpace : THREE.NoColorSpace;
    t.anisotropy = Math.min(8, this.renderer.capabilities.getMaxAnisotropy());
    return t;
  }

  private async texture(path: string, srgb: boolean): Promise<THREE.Texture> {
    const url = URL.createObjectURL(new Blob([await this.assets!.read(path)], { type: "image/jpeg" }));
    try {
      const t = await new THREE.TextureLoader().loadAsync(url);
      t.colorSpace = srgb ? THREE.SRGBColorSpace : THREE.NoColorSpace;
      t.anisotropy = Math.min(8, this.renderer.capabilities.getMaxAnisotropy());
      return t;
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  private async texSet(f: NonNullable<AssetFiles>): Promise<TexSet> {
    if (f.gpu) {
      const gpu = f.gpu;
      try {
        const [color, normal, rough] = await Promise.all([this.compressedTexture(gpu.color, true), this.compressedTexture(gpu.normal, false), this.compressedTexture(gpu.rough, false)]);
        return { color, normal, rough, size: f.size_m, avg: f.avg };
      } catch (e) {
        console.warn("KTX2 maps could not be used, the JPGs instead:", e); // eslint-disable-line no-console
      }
    }
    const [color, normal, rough] = await Promise.all([this.texture(f.files.color, true), this.texture(f.files.normal, false), this.texture(f.files.rough, false)]);
    if (!f.gpu && f.dir) this.assets?.compress?.(f.dir);
    return { color, normal, rough, size: f.size_m, avg: f.avg };
  }

  /** Swap the flat colours for scanned materials as their files become available. */
  private async texturize(): Promise<void> {
    if (!this.assets || !this.house) return;
    const ids = [...new Set(Object.values(this.house.materials ?? {}).map((m) => m.texture).filter((x): x is string => !!x))].filter((id) => !this.texCache.has(id));
    if (!ids.length) return;
    const found = await this.assets.local(ids).catch(() => ({}) as Record<string, AssetFiles>);
    const loading = ids
      .filter((id) => found[id])
      .map((id) => {
        const p = this.texSet(found[id]!).catch(() => null);
        this.texCache.set(id, p);
        return p.then((t) => {
          this.texReady.set(id, t);
          if (t) this.source(id);
        });
      });
    await Promise.all(loading);
    if (loading.length && !this.disposed) {
      this.reapply();
      if (this.tracer) void this.photoScene();
    }
  }

  // ------------------------------------------------------------------ real furniture models
  private async loadModel(id: string, f: { gltf: string; files: Record<string, string> }): Promise<THREE.Object3D | null> {
    const urls = new Map<string, string>();
    try {
      for (const [rel, path] of Object.entries(f.files)) urls.set(rel, URL.createObjectURL(new Blob([await this.assets!.read(path)])));
      const mgr = new THREE.LoadingManager();
      mgr.setURLModifier((u) => urls.get(decodeURIComponent(u).replace(/^\.\//, "")) ?? u);
      const gltf = await new GLTFLoader(mgr).parseAsync(await this.assets!.read(f.gltf), "");
      const m = gltf.scene;
      m.traverse((o) => {
        const mesh = o as THREE.Mesh;
        if (mesh.isMesh) mesh.castShadow = mesh.receiveShadow = true;
      });
      this.source(id);
      return m;
    } catch {
      return null;
    } finally {
      for (const u of urls.values()) URL.revokeObjectURL(u);
    }
  }

  /** Put the real models in place of the plain furniture shapes that have one. */
  private async furnish(): Promise<void> {
    if (!this.assets || !this.house || !this.root) return;
    const items = this.house.levels.flatMap((lv) => (lv.furniture ?? []).filter((f) => f.asset).map((f) => ({ f, elev: lv.elevation ?? 0 })));
    const ids = [...new Set(items.map((i) => i.f.asset!))].filter((id) => !this.modelCache.has(id));
    if (ids.length) {
      const found = await this.assets.models(ids).catch(() => ({}) as Record<string, null>);
      for (const id of ids) if (found[id]) this.modelCache.set(id, this.loadModel(id, found[id]!));
    }
    const root = this.root;
    for (const { f, elev } of items) {
      const proto = await this.modelCache.get(f.asset!);
      if (!proto || this.root !== root) continue;
      const node = this.nodeOf(f.id);
      if (!node || node.userData.hg_model === f.asset) continue;
      // the model, its footprint centred and standing on z = 0, squeezed to the furniture's size
      const inner = proto.clone(true);
      const box = new THREE.Box3().setFromObject(inner);
      const sz = box.getSize(new THREE.Vector3()), c = box.getCenter(new THREE.Vector3());
      inner.position.set(-c.x, -box.min.y, -c.z);
      const scaled = new THREE.Group();
      scaled.add(inner);
      const [w, d, h] = f.size;
      scaled.scale.set(w / Math.max(sz.x, 1e-3), h / Math.max(sz.y, 1e-3), d / Math.max(sz.z, 1e-3));
      const placed = new THREE.Group(); // glTF's front is +z = plan -y (south) = rotation 0
      placed.add(scaled);
      placed.position.set(f.position[0], elev + f.position[2], -f.position[1]);
      placed.rotation.y = THREE.MathUtils.degToRad(f.rotation_deg ?? 0);
      // the model takes the plain shape's place and identity (selection, outline, focus); the shape
      // stays, hidden, so the path tracer never sees a mesh without geometry
      const parent = node.parent ?? root;
      parent.updateWorldMatrix(true, false);
      placed.updateMatrixWorld(true);
      placed.applyMatrix4(parent.matrixWorld.clone().invert());
      placed.userData = { ...node.userData, hg_model: f.asset };
      placed.traverse((o) => { if ((o as THREE.Mesh).isMesh) o.castShadow = o.receiveShadow = true; });
      parent.add(placed);
      node.visible = false;
      node.userData = { replaced_by: f.asset };
      if (this.selected === node) {
        this.selected = placed;
        this.outline(placed);
      }
    }
    if (this.tracer) void this.photoScene();
  }

  /** Connect the viewer to the asset source; loads the sky and the paint base. */
  async useAssets(src: AssetSource): Promise<void> {
    this.assets = src;
    await this.setSky();
    void this.texturize();
    void this.furnish();
  }

  /** A material or sky arrived (downloaded in the background): use it. */
  assetReady(id: string, kind: string): void {
    if (kind === "sky") void this.setSky(id);
    else if (kind === "model") {
      this.modelCache.delete(id);
      void this.furnish();
    }
    else {
      this.texCache.delete(id);
      void this.texturize();
    }
  }

  async setSky(id?: string): Promise<void> {
    if (!this.assets) return;
    const s = await this.assets.sky(id).catch(() => null);
    if (!s) return;
    if (s.paint_base && !this.paintBase) {
      this.paintBase = await this.texSet(s.paint_base).catch(() => null);
      this.reapply();
    }
    if (!s.file || s.id === this.skyId) return;
    const d = new HDRLoader().parse(await this.assets.read(s.file)) as { data: Uint16Array | Float32Array; width: number; height: number; type: THREE.TextureDataType; flipY?: boolean };
    const t = new THREE.DataTexture(d.data, d.width, d.height, THREE.RGBAFormat, d.type);
    t.colorSpace = THREE.LinearSRGBColorSpace;
    t.mapping = THREE.EquirectangularReflectionMapping;
    t.minFilter = t.magFilter = THREE.LinearFilter;
    t.generateMipmaps = false;
    t.flipY = d.flipY ?? true;
    t.needsUpdate = true;
    const pm = new THREE.PMREMGenerator(this.renderer);
    const env = pm.fromEquirectangular(t).texture;
    pm.dispose();
    this.skyPmrem?.dispose();
    this.skyPmrem = env;
    this.skyEquirect = t;
    if (!this.tracer) this.scene.environment = env;
    else this.scene.environment = t;
    this.scene.environmentIntensity = 1.0;
    (this.scene.background as THREE.Texture | null)?.dispose?.();
    this.scene.background = t;
    this.dome.visible = false;
    // the sky lights the scene now; a soft fill stands in for light bounced indoors (until lightmaps)
    this.hemi.color.set("#f4f1ea");
    this.hemi.groundColor.set("#b9ab96");
    this.hemi.intensity = this.baked ? 0 : 0.9;
    this.headlamp.intensity = this.baked ? 0 : 3;
    this.skyId = s.id;
    this.source(s.id);
  }

  // ------------------------------------------------------------------ baked lighting
  /** Show the house as baked in Blender (second UVs) with its lightmap: the sky's light and the
   * sun's bounce come from the bake, the sun's direct light and its shadows stay live. */
  async loadBaked(house: House, glb: ArrayBuffer, hdr: ArrayBuffer, frame = false): Promise<void> {
    const d = new HDRLoader().parse(hdr) as { data: Uint16Array | Float32Array; width: number; height: number; type: THREE.TextureDataType };
    const map = new THREE.DataTexture(d.data, d.width, d.height, THREE.RGBAFormat, d.type);
    map.colorSpace = THREE.LinearSRGBColorSpace;
    map.channel = 1; // the second UV set
    map.flipY = false;
    map.minFilter = THREE.LinearFilter;
    map.magFilter = THREE.LinearFilter;
    map.generateMipmaps = false;
    map.needsUpdate = true;
    await this.load(house, glb, frame);
    this.lightmap?.dispose();
    this.lightmap = map;
    this.litCopies.clear();
    this.root?.traverse((o) => {
      const m = o as THREE.Mesh;
      if (!m.isMesh || !m.geometry.attributes.uv1) return;
      const lits = ([] as THREE.Material[]).concat(m.material).map((mat) => {
        const std = mat as THREE.MeshPhysicalMaterial;
        if (mat.transparent || (std.transmission ?? 0) > 0) return mat; // glass: not baked
        let lit = this.litCopies.get(mat);
        if (!lit) {
          lit = (mat as THREE.MeshStandardMaterial).clone();
          lit.lightMap = map;
          lit.lightMapIntensity = Math.PI; // Cycles' diffuse bake is irradiance / pi
          // the sky's diffuse light is in the bake (with the walls' shadowing): keep only its
          // reflections, or rooms glow with sky light that never got past the walls
          lit.onBeforeCompile = (sh) => {
            sh.fragmentShader = sh.fragmentShader.replace(
              "#include <lights_fragment_maps>",
              THREE.ShaderChunk.lights_fragment_maps.replace("iblIrradiance += getIBLIrradiance( geometryNormal );", ""),
            );
          };
          lit.customProgramCacheKey = () => "baked";
          this.litCopies.set(mat, lit);
        }
        return lit;
      });
      m.material = Array.isArray(m.material) ? lits : lits[0]!;
    });
    this.setBaked(true);
    if (this.tracer) void this.photoScene();
  }

  private setBaked(on: boolean): void {
    this.baked = on;
    if (!this.skyId) return;
    this.hemi.intensity = on ? 0 : 0.9; // the bake has the sky light and the bounce
    this.headlamp.intensity = on ? 0 : 3;
    this.exposure();
  }

  /** Baked light is physical: rooms are a stop darker than outside, so walking opens up a stop,
   * as a camera (or an eye) would. */
  private exposure(): void {
    this.renderer.toneMappingExposure = this.baked && this.walking ? 2.2 : 1.1;
  }

  /** Outline an element: the edges of its meshes, visible through walls. */
  private outline(node: THREE.Object3D | null): void {
    for (const c of [...this.highlight.children]) {
      (c as THREE.LineSegments).geometry.dispose();
      this.highlight.remove(c);
    }
    this.highlight.visible = !!node;
    node?.updateWorldMatrix(true, true);
    node?.traverse((o) => {
      const m = o as THREE.Mesh;
      if (!m.isMesh) return;
      const lines = new THREE.LineSegments(new THREE.EdgesGeometry(m.geometry, 25), OUTLINE);
      lines.applyMatrix4(m.matrixWorld);
      lines.renderOrder = 10;
      this.highlight.add(lines);
    });
  }

  // ------------------------------------------------------------------ measuring
  measuring = false;
  private measured: { point: THREE.Vector3; kind: string; id: string }[] = [];
  private measureGroup = new THREE.Group();
  private dotTexture?: THREE.CanvasTexture;

  /** Click two points to measure between them; another click starts a new measurement. */
  setMeasuring(on: boolean): void {
    this.measuring = on;
    if (on) this.stopWalk();
    this.clearMeasure();
    this.renderer.domElement.style.cursor = on ? "crosshair" : "";
  }

  clearMeasure(): void {
    this.measured = [];
    this.drawMeasure();
  }

  private addMeasurePoint(ndc: THREE.Vector2): void {
    if (!this.root) return;
    this.ray.setFromCamera(ndc, this.camera);
    this.ray.far = Infinity;
    const hit = this.ray.intersectObject(this.root, true).find((h) => isVisible(h.object) && hgOf(h.object));
    if (!hit) return;
    const node = hgOf(hit.object)!;
    if (this.measured.length >= 2) this.measured = [];
    this.measured.push({ point: hit.point.clone(), kind: String(node.userData.hg_kind ?? ""), id: String(node.userData.hg_id ?? "") });
    this.drawMeasure();
  }

  private drawMeasure(): void {
    const g = this.measureGroup;
    for (const c of [...g.children]) {
      g.remove(c);
      (c as THREE.Mesh).geometry?.dispose();
    }
    if (!g.parent) this.scene.add(g);
    const color = new THREE.Color("#e8590c");
    const pts = this.measured.map((m) => m.point);
    // round dots of a fixed size on screen (white rim, orange centre), drawn over everything
    if (!this.dotTexture) {
      const c = document.createElement("canvas");
      c.width = c.height = 64;
      const x = c.getContext("2d")!;
      x.fillStyle = "#ffffff";
      x.beginPath();
      x.arc(32, 32, 30, 0, Math.PI * 2);
      x.fill();
      x.fillStyle = "#e8590c";
      x.beginPath();
      x.arc(32, 32, 20, 0, Math.PI * 2);
      x.fill();
      this.dotTexture = new THREE.CanvasTexture(c);
      this.dotTexture.colorSpace = THREE.SRGBColorSpace;
    }
    const dots = new THREE.Points(
      new THREE.BufferGeometry().setFromPoints(pts),
      new THREE.PointsMaterial({ map: this.dotTexture, size: 16, sizeAttenuation: false, depthTest: false, transparent: true, alphaTest: 0.1 }),
    );
    dots.renderOrder = 1001;
    g.add(dots);
    if (pts.length === 2) {
      const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), new THREE.LineBasicMaterial({ color, depthTest: false, transparent: true }));
      line.renderOrder = 999;
      g.add(line);
    }
    const out: Measurement | null = this.measured.length
      ? { points: this.measured.map((m) => toModel(m.point).map((v) => Math.round(v * 1000) / 1000) as V3), on: this.measured.map(({ kind, id }) => ({ kind, id })) }
      : null;
    if (out && pts.length === 2) {
      const [a, b] = pts as [THREE.Vector3, THREE.Vector3];
      out.distance = a.distanceTo(b);
      out.horizontal = Math.hypot(b.x - a.x, b.z - a.z);
      out.vertical = Math.abs(b.y - a.y);
    }
    this.events.measure?.(out);
    this.wake();
  }

  // ------------------------------------------------------------------ views
  /** Look at the whole house from above or straight from one side. */
  viewFrom(name: ViewName): void {
    if (!this.root) return;
    this.stopWalk();
    this.fly = null;
    const box = new THREE.Box3();
    this.root.traverse((o) => {
      if ((o as THREE.Mesh).isMesh && hgOf(o)?.userData.hg_kind !== "ground") box.expandByObject(o);
    });
    if (box.isEmpty()) return;
    const c = box.getCenter(new THREE.Vector3());
    const size = box.getSize(new THREE.Vector3());
    if (this.camera.fov !== 60) {
      this.camera.fov = 60;
      this.camera.updateProjectionMatrix();
    }
    const half = Math.tan((30 * Math.PI) / 180);
    const fit = (w: number, h: number) => Math.max(h / 2 / half, w / 2 / half / this.camera.aspect) * 1.15;
    const dir: Record<ViewName, THREE.Vector3> = {
      top: new THREE.Vector3(0, 1, 0.0001),
      front: new THREE.Vector3(0, 0, 1), // from the south (model -y)
      back: new THREE.Vector3(0, 0, -1),
      left: new THREE.Vector3(-1, 0, 0),
      right: new THREE.Vector3(1, 0, 0),
    };
    const d = dir[name];
    const dist =
      name === "top" ? fit(size.x, size.z) + size.y / 2
      : name === "front" || name === "back" ? fit(size.x, size.y) + size.z / 2
      : fit(size.z, size.y) + size.x / 2;
    this.orbit.target.copy(c);
    this.camera.position.copy(c).addScaledVector(d, dist);
    this.camera.lookAt(c);
    this.orbit.update();
  }

  frameAll(): void {
    if (!this.root) return;
    this.fly = null;
    const box = new THREE.Box3();
    this.root.traverse((o) => {
      if ((o as THREE.Mesh).isMesh && hgOf(o)?.userData.hg_kind !== "ground") box.expandByObject(o);
    });
    if (box.isEmpty()) return;
    const c = box.getCenter(new THREE.Vector3());
    const r = Math.max(16, box.getSize(new THREE.Vector3()).length() * 1.1) / Math.min(1, this.camera.aspect); // narrow views: step back
    this.orbit.target.copy(c);
    if (this.camera.fov !== 60) {
      this.camera.fov = 60; // after a photo view
      this.camera.updateProjectionMatrix();
    }
    this.camera.position.set(c.x - r * 0.8, c.y + r * 0.55, c.z - r * 0.8); // from the north-west
  }

  /** Look at the model as a calibrated photo's camera saw it (model coordinates; OpenCV-style
   * camera: forward, up, vertical field of view). The whole photo fits the view. */
  viewFromPhoto(cam: { position: V3; forward: V3; up: V3; vfov_deg: number; width: number; height: number }): void {
    this.stopWalk();
    this.fly = null;
    const photoAspect = cam.width / cam.height;
    let fov = cam.vfov_deg;
    if (this.camera.aspect < photoAspect) fov = (2 * Math.atan(Math.tan((fov * Math.PI) / 360) * (photoAspect / this.camera.aspect)) * 180) / Math.PI;
    this.camera.fov = fov;
    this.camera.updateProjectionMatrix();
    this.camera.position.copy(fromModel(cam.position));
    this.camera.up.copy(fromModel(cam.up)).normalize();
    const f = fromModel(cam.forward).normalize();
    this.orbit.target.copy(this.camera.position).add(f.multiplyScalar(10));
    this.camera.lookAt(this.orbit.target);
    this.orbit.update();
    this.camera.up.set(0, 1, 0);
  }

  /** Look from `at` towards `look` (model coordinates). */
  setView(at: V3, look: V3): void {
    this.camera.position.copy(fromModel(at));
    this.orbit.target.copy(fromModel(look));
    this.orbit.update();
  }

  // ------------------------------------------------------------------ visibility
  setRoof(on: boolean): void {
    this.showRoof = on;
    this.applyVisibility();
  }

  setCut(level: string): void {
    this.cutLevel = level;
    if (level) this.showRoof = false;
    this.applyVisibility();
  }

  setFurniture(on: boolean): void {
    this.showFurniture = on;
    this.applyVisibility();
    this.wake();
  }

  private applyVisibility(): void {
    if (!this.root) return;
    const cutZ = this.cutLevel ? (this.levels.get(this.cutLevel) ?? Infinity) : Infinity;
    this.root.traverse((o) => {
      const k = o.userData?.hg_kind as string | undefined;
      if (!k) return;
      const lvl = o.userData.hg_level as string;
      const z = lvl ? this.levels.get(lvl) : undefined;
      let vis = true;
      if (k === "roof" || k === "panel") vis = this.showRoof && !this.cutLevel;
      else if (k === "ceiling") vis = this.showRoof && (z === undefined || z < cutZ);
      else if (z !== undefined && z > cutZ + 0.01) vis = false;
      if (k === "furniture" && !this.showFurniture) vis = false;
      o.visible = vis;
    });
  }

  // ------------------------------------------------------------------ selection
  private pickAt(ndc: THREE.Vector2): { node: THREE.Object3D; hit: THREE.Intersection } | null {
    if (!this.root) return null;
    this.ray.setFromCamera(ndc, this.camera);
    this.ray.far = Infinity;
    const hits = this.ray.intersectObject(this.root, true).filter((h) => isVisible(h.object));
    for (const h of hits) {
      const node = hgOf(h.object);
      if (node && node.userData.hg_kind !== "ground") return { node, hit: h };
      if (node) return null;
    }
    return null;
  }

  /** The rendered view (for mark-up snapshots; the drawing buffer is preserved). */
  get canvas(): HTMLCanvasElement {
    this.composer.render();
    return this.renderer.domElement;
  }

  /** What is under a point of the view (CSS px from the view's top-left), ground included. */
  pickScreen(x: number, y: number): Pick | null {
    if (!this.root) return null;
    const r = this.renderer.domElement.getBoundingClientRect();
    this.ray.setFromCamera(new THREE.Vector2((x / r.width) * 2 - 1, -(y / r.height) * 2 + 1), this.camera);
    this.ray.far = Infinity;
    for (const h of this.ray.intersectObject(this.root, true)) {
      if (!isVisible(h.object)) continue;
      const node = hgOf(h.object);
      if (!node) continue;
      const n = h.face ? h.face.normal.clone().transformDirection(h.object.matrixWorld) : new THREE.Vector3();
      const r3 = (v: V3) => v.map((q) => +q.toFixed(3)) as V3;
      return { kind: node.userData.hg_kind, id: node.userData.hg_id, level: node.userData.hg_level || null, point: r3(toModel(h.point)), normal: r3(toModel(n)) };
    }
    return null;
  }

  private select(node: THREE.Object3D, hit: THREE.Intersection): void {
    this.selected = node;
    this.outline(node);
    const n = hit.face ? hit.face.normal.clone().transformDirection(hit.object.matrixWorld) : new THREE.Vector3();
    const r3 = (v: V3) => v.map((x) => +x.toFixed(3)) as V3;
    this.events.select({
      kind: node.userData.hg_kind,
      id: node.userData.hg_id,
      level: node.userData.hg_level || null,
      point: r3(toModel(hit.point)),
      normal: r3(toModel(n)),
    });
  }

  private reselect(kind: string, id: string): void {
    let found: THREE.Object3D | null = null;
    this.root?.traverse((o) => {
      if (!found && o.userData?.hg_id === id && o.userData.hg_kind === kind) found = o;
    });
    if (found) {
      this.selected = found;
      this.outline(found);
    } else this.clearSelection();
  }

  private nodeOf(id: string): THREE.Object3D | null {
    let node: THREE.Object3D | null = null;
    this.root?.traverse((o) => {
      if (!node && o.userData?.hg_id === id && o.userData.hg_kind !== "door_leaf") node = o;
    });
    return node;
  }

  /** Select an element by id and glide the view to it (an agent's `show`). Returns false if not found. */
  focus(id: string): boolean {
    const n = this.nodeOf(id);
    if (!n) return false;
    const box = new THREE.Box3().setFromObject(n);
    const c = box.getCenter(new THREE.Vector3());
    if (!this.walking) {
      const r = Math.max(4, box.getSize(new THREE.Vector3()).length() * 1.6);
      const dir = this.camera.position.clone().sub(this.orbit.target).normalize();
      this.fly = { p0: this.camera.position.clone(), p1: c.clone().add(dir.multiplyScalar(r)), t0: this.orbit.target.clone(), t1: c, t: 0 };
    }
    this.selected = n;
    this.outline(n);
    this.events.select({ kind: n.userData.hg_kind, id, level: n.userData.hg_level || null, point: toModel(c), normal: [0, 0, 0] });
    return true;
  }

  /** Briefly outline elements that just changed (e.g. what an agent did). */
  flash(ids: string[], ms = 2600): void {
    for (const f of this.flashes) this.scene.remove(f.box);
    this.flashes = [];
    const until = performance.now() + ms;
    for (const id of ids.slice(0, 40)) {
      const node = this.nodeOf(id);
      if (!node) continue;
      const box = new THREE.BoxHelper(node, 0x37c8b4);
      (box.material as THREE.LineBasicMaterial).transparent = true;
      this.scene.add(box);
      this.flashes.push({ box, node, until });
    }
  }

  clearSelection(): void {
    this.selected = null;
    this.outline(null);
    this.events.select(null);
  }

  private ndcOf(e: MouseEvent): THREE.Vector2 {
    const r = this.renderer.domElement.getBoundingClientRect();
    return new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
  }

  private onDown = (e: PointerEvent) => {
    this.downAt = [e.clientX, e.clientY];
    this.fly = null; // the user takes over the camera
  };

  private onUp = (e: PointerEvent) => {
    if (!this.root || !this.downAt) return;
    const moved = Math.hypot(e.clientX - this.downAt[0], e.clientY - this.downAt[1]);
    this.downAt = null;
    if (moved > 4) return;
    if (this.measuring && !this.walking) {
      this.addMeasurePoint(this.ndcOf(e));
      return;
    }
    if (this.walking && !this.walk.isLocked) {
      this.walk.lock();
      return;
    }
    const p = this.pickAt(this.walk.isLocked ? new THREE.Vector2(0, 0) : this.ndcOf(e));
    if (p) this.select(p.node, p.hit);
    else this.clearSelection();
  };

  private onDbl = (e: MouseEvent) => {
    if (!this.root || this.walk.isLocked) return;
    const p = this.pickAt(this.ndcOf(e));
    if (p && WALKABLE.has(p.node.userData.hg_kind)) this.startWalk(p.hit.point);
  };

  private onKey = (e: KeyboardEvent) => {
    const t = (e.target as HTMLElement)?.tagName;
    if (t !== "TEXTAREA" && t !== "INPUT") this.keys.add(e.code);
  };

  private onKeyUp = (e: KeyboardEvent) => {
    this.keys.delete(e.code);
  };

  // ------------------------------------------------------------------ walking
  startWalk(at?: THREE.Vector3): void {
    if (this.tracer) this.stopPhoto();
    if (!this.root || !this.house) return;
    if (at) {
      this.camera.position.set(at.x, at.y + EYE, at.z);
      this.feetY = at.y;
    } else {
      const lvl = this.house.levels.find((l) => (l.elevation ?? 0) === 0 && (l.rooms ?? []).length) ?? this.house.levels[0];
      const rooms = lvl.rooms ?? [];
      const r = rooms.find((r) => /diele|flur|hall|entr/i.test(r.id + r.name)) ?? rooms[0];
      const poly = r?.polygon ?? [[0, 0]];
      const cx = poly.reduce((s, p) => s + p[0], 0) / poly.length;
      const cy = poly.reduce((s, p) => s + p[1], 0) / poly.length;
      this.feetY = lvl.elevation ?? 0;
      this.camera.position.set(cx, this.feetY + EYE, -cy);
    }
    this.eyeY = null;
    this.camera.rotation.set(0, 0, 0);
    this.orbit.enabled = false;
    this.walking = true;
    this.exposure();
    this.cutLevel = "";
    this.showRoof = true;
    this.applyVisibility();
    this.events.mode("walk", false);
    this.walk.lock();
  }

  stopWalk(): void {
    this.walk.unlock();
    this.walking = false;
    this.exposure();
    this.orbit.enabled = true;
    const dir = new THREE.Vector3();
    this.camera.getWorldDirection(dir);
    this.orbit.target.copy(this.camera.position).add(dir.multiplyScalar(2));
    this.events.mode("orbit", false);
  }

  private meshes(kinds: Set<string>): THREE.Object3D[] {
    const out: THREE.Object3D[] = [];
    this.root?.traverse((o) => {
      if ((o as THREE.Mesh).isMesh && isVisible(o) && kinds.has(hgOf(o)?.userData.hg_kind)) out.push(o);
    });
    return out;
  }

  private walkStep(dt: number): void {
    const fwd = new THREE.Vector3();
    this.camera.getWorldDirection(fwd);
    fwd.y = 0;
    fwd.normalize();
    const right = new THREE.Vector3().crossVectors(fwd, this.camera.up).normalize();
    const mv = new THREE.Vector3();
    const k = this.keys;
    if (k.has("KeyW") || k.has("ArrowUp")) mv.add(fwd);
    if (k.has("KeyS") || k.has("ArrowDown")) mv.sub(fwd);
    if (k.has("KeyD") || k.has("ArrowRight")) mv.add(right);
    if (k.has("KeyA") || k.has("ArrowLeft")) mv.sub(right);
    if (mv.lengthSq() > 0) {
      const sol = this.meshes(SOLID);
      mv.normalize().multiplyScalar(SPEED * (k.has("ShiftLeft") ? 2.2 : 1) * dt);
      for (const axis of [new THREE.Vector3(mv.x, 0, 0), new THREE.Vector3(0, 0, mv.z)]) {
        const len = axis.length();
        if (len < 1e-6) continue;
        const dir = axis.clone().normalize();
        let blocked = false;
        for (const h of [STEP + 0.05, 1.0, 1.5]) {
          this.ray.set(new THREE.Vector3(this.camera.position.x, this.feetY + h, this.camera.position.z), dir);
          this.ray.far = RADIUS + len;
          if (this.ray.intersectObjects(sol, false).length) {
            blocked = true;
            break;
          }
        }
        if (!blocked) this.camera.position.add(axis);
      }
    }
    // follow the floor: step up stairs, fall down wells
    this.ray.set(new THREE.Vector3(this.camera.position.x, this.feetY + STEP, this.camera.position.z), new THREE.Vector3(0, -1, 0));
    this.ray.far = 50;
    const hit = this.ray.intersectObjects(this.meshes(WALKABLE), false)[0];
    if (hit) {
      if (hit.point.y > this.feetY) {
        this.feetY = hit.point.y;
        this.fallV = 0;
      } else {
        this.fallV += 9.8 * dt;
        this.feetY = Math.max(hit.point.y, this.feetY - this.fallV * dt);
        if (this.feetY === hit.point.y) this.fallV = 0;
      }
    }
    const want = this.feetY + EYE;
    if (this.eyeY === null || Math.abs(want - this.eyeY) > 1.2) this.eyeY = want; // teleport / level change
    else this.eyeY += (want - this.eyeY) * Math.min(1, dt * 12);
    this.camera.position.y = this.eyeY;
  }

  private frame(): void {
    const dt = Math.min(this.clock.getDelta(), 0.05);
    if (this.walking && this.walk.isLocked) this.walkStep(dt);
    else if (this.orbit.enabled) {
      if (this.fly) {
        const f = this.fly;
        f.t = Math.min(1, f.t + dt / 0.7);
        const k = f.t * f.t * (3 - 2 * f.t); // smoothstep
        this.camera.position.lerpVectors(f.p0, f.p1, k);
        this.orbit.target.lerpVectors(f.t0, f.t1, k);
        if (f.t >= 1) this.fly = null;
      }
      this.orbit.update();
    }
    if (this.flashes.length) {
      const now = performance.now();
      for (const f of this.flashes) {
        const left = (f.until - now) / 2600;
        (f.box.material as THREE.LineBasicMaterial).opacity = Math.max(0, left) * (0.6 + 0.4 * Math.sin(now / 120));
      }
      if (now > this.flashes[0]!.until) {
        for (const f of this.flashes) this.scene.remove(f.box);
        this.flashes = [];
      }
    }
    if (this.tracer) {
      this.tracer.renderSample();
      return;
    }
    const now = performance.now();
    const moved = !this.camera.position.equals(this.lastPos) || !this.camera.quaternion.equals(this.lastQuat);
    const busy = moved || this.fly || this.flashes.length || (this.walking && this.walk.isLocked) || this.keys.size > 0 || now < this.wakeUntil;
    if (!busy && now - this.lastDraw < 500) return;
    if (moved) this.wake(300); // damping: let the camera settle
    this.lastPos.copy(this.camera.position);
    this.lastQuat.copy(this.camera.quaternion);
    this.lastDraw = now;
    this.composer.render();
  }
}
