import { createRoot } from "react-dom/client";
import App from "./App";
import { initCore } from "./core/pitwall-core.js";
import "./styles.css";

const root = createRoot(document.getElementById("root")!);
initCore().then(
  () => root.render(<App />),
  (err) => root.render(<pre style={{ padding: 24, color: "#eef0f4" }}>Failed to load Pitwall WASM core: {String(err)}</pre>),
);

if ("serviceWorker" in navigator && import.meta.env.PROD) {
  addEventListener("load", () => navigator.serviceWorker.register(import.meta.env.BASE_URL + "sw.js").catch(() => {}));
}
