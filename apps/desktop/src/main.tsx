import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { HashRouter } from "react-router-dom";
import "./service/tauriBridge";
import App from "./App";
import { AppearanceProvider } from "./design-system/Appearance";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <AppearanceProvider>
      <HashRouter>
        <App />
      </HashRouter>
    </AppearanceProvider>
  </StrictMode>,
);
