export interface SceneEnv {
  width: number;
  reducedMotion: boolean;
  webgl: boolean;
  saveData: boolean;
  cores: number;
  preference: "on" | "off" | null;
}

/** "full" runs the 3D scene; "lite" shows the static card and never downloads three.js. */
export function pickSceneMode(env: SceneEnv): "full" | "lite" {
  if (!env.webgl || env.preference === "off" || env.width < 861) return "lite";
  if (env.preference === "on") return "full";
  return env.reducedMotion || env.saveData || env.cores <= 2 ? "lite" : "full";
}

export function readSceneEnv(preference: SceneEnv["preference"]): SceneEnv {
  const nav = navigator as Navigator & { connection?: { saveData?: boolean } };
  const probe = () => {
    try {
      return !!window.WebGL2RenderingContext && !!document.createElement("canvas").getContext("webgl2");
    } catch {
      return false;
    }
  };
  const wide = window.innerWidth >= 861;
  return {
    width: window.innerWidth,
    reducedMotion: window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false,
    webgl: wide && !!window.WebGL2RenderingContext && probe(),
    saveData: nav.connection?.saveData ?? false,
    cores: navigator.hardwareConcurrency ?? 4,
    preference,
  };
}
