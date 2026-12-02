import { createRoot } from "react-dom/client";
import Control from "./pages/Control";
import Stage from "./pages/Stage";
import "./styles.css";

const isStage = location.pathname.startsWith("/stage");
document.body.className = isStage ? "stage-body" : "control-body";
createRoot(document.getElementById("root")!).render(isStage ? <Stage /> : <Control />);
