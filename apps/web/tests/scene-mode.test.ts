import { describe, expect, it } from "vitest";
import { pickSceneMode, type SceneEnv } from "@/lib/scene-mode";

const desktop: SceneEnv = { width: 1280, reducedMotion: false, webgl: true, saveData: false, cores: 8, preference: null };

describe("3D or lightweight", () => {
  it("runs 3D on a capable desktop", () => expect(pickSceneMode(desktop)).toBe("full"));

  it("stays light on phones, weak devices and reduced motion", () => {
    const cases: Partial<SceneEnv>[] = [{ width: 390 }, { webgl: false }, { saveData: true }, { cores: 2 },
      { reducedMotion: true }, { preference: "off" }];
    for (const c of cases) expect(pickSceneMode({ ...desktop, ...c }), JSON.stringify(c)).toBe("lite");
  });

  it("lets the user turn 3D on, but not on a phone", () => {
    expect(pickSceneMode({ ...desktop, reducedMotion: true, preference: "on" })).toBe("full");
    expect(pickSceneMode({ ...desktop, width: 390, preference: "on" })).toBe("lite");
  });
});
