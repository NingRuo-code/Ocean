/* Frozen public demonstration. No target observations are loaded by this module. */
window.OceanAdviceModel = (() => {
  const threshold = 6;
  const artifact = "sha256:4185fbff6f8cea6c51534e4618192f3e5b5e28808f133a4a5d24fa980e79ba98";
  // Digest of JSON.stringify on the exported data object, independent of file line endings.
  const payload = "919c47873f5dc9ff4f8aeedc9f3de2d3d714053c173b3998938543ec03f9b01c";

  async function verify(demo) {
    if (!demo) throw Error("缺少演示模型文件 fishing-advice-demo.js。");
    if (demo.schema !== "ocean-public-forecast-demo/v1" || demo.artifact !== artifact ||
        demo.method !== "ridge_base" || demo.lead_days !== 1 || demo.threshold !== threshold) {
      throw Error("演示模型版本不符，应使用提前一天的八月岭回归。");
    }
    if (!globalThis.crypto?.subtle) throw Error("无法校验模型摘要，请使用本机地址打开。");
    const bytes = new TextEncoder().encode(JSON.stringify(demo));
    const actual = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
    const hex = Array.from(actual, b => b.toString(16).padStart(2, "0")).join("");
    if (hex !== payload) throw Error("演示参数或输入摘要与冻结记录不符。");
    return true;
  }

  function predict(demo, features) {
    if (!Array.isArray(features) || features.length !== 3 ||
        !Number.isFinite(features[0]) || !Number.isFinite(features[2]) ||
        !(features[1] === null || Number.isFinite(features[1]))) {
      throw Error("缺少可用的活动或环境输入。");
    }
    const {coef, mean, scale, intercept} = demo.model;
    const intensity = features.reduce((sum, value, i) =>
      sum + ((value ?? demo.medians[i]) - mean[i]) / scale[i] * coef[i], intercept);
    if (!Number.isFinite(intensity)) throw Error("模型未返回有效强度。");
    return intensity;
  }

  function describe(intensity) {
    if (!Number.isFinite(intensity)) throw Error("模型未返回有效强度。");
    const comparison = intensity === threshold ? "等于" : intensity > threshold ? "高于" : "低于";
    const rounded = intensity.toFixed(2);
    const shown = Number(rounded) === threshold && intensity !== threshold ? String(intensity) : rounded;
    return {
      verdict: intensity >= threshold ? "值得捕捞" : "不建议捕捞",
      reason: "预计活动强度 " + shown + "，" + comparison + "演示阈值 " + threshold + "。",
    };
  }
  return {verify, predict, describe};
})();
