import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "./styles.css";
import "./events-overrides.css";
import "./upload.css";
import "./tasks.css";

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
