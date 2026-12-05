/**
 * Plain-language explanations for microphone and camera problems, mapped from
 * the DOMException names getUserMedia throws, plus the two silent failures
 * seen on real laptops: a microphone muted in Windows (the browser gets a
 * "muted" track of pure silence) and a camera that delivers a black picture
 * (privacy shutter or camera-off key).
 */
export type Device = "microphone" | "camera" | "microphone and camera";

export interface MediaProblem {
  code: "insecure" | "unsupported" | "blocked" | "not-found" | "in-use" | "unplugged" | "muted" | "silent" | "dark" | "unknown";
  title: string;
  detail: string;
}

const it = (d: Device) => (d === "microphone and camera" ? "them" : "it");

export function insecureContextProblem(): MediaProblem {
  return {
    code: "insecure",
    title: "Open the app at http://localhost:3000",
    detail: "Browsers only allow the microphone and camera on secure pages. An address like http://192.168.x.x does not "
      + "count, but http://localhost does. Open http://localhost:3000 on this computer.",
  };
}

export function unsupportedProblem(): MediaProblem {
  return {
    code: "unsupported",
    title: "This browser cannot use a microphone here",
    detail: "Use a recent Chrome or Edge on this computer, or type your answers instead.",
  };
}

/** Turn whatever getUserMedia threw into something a candidate can act on. */
export function describeMediaError(err: unknown, device: Device): MediaProblem {
  const name = err && typeof err === "object" && "name" in err ? String((err as { name: unknown }).name) : "";
  const Device = device.charAt(0).toUpperCase() + device.slice(1);
  switch (name) {
    case "NotAllowedError":
    case "PermissionDeniedError":
    case "SecurityError":
      return {
        code: "blocked",
        title: `${Device} access is blocked`,
        detail: `In Chrome, click the icon at the left of the address bar, open Site settings and set the ${device} to `
          + `Allow, then reload this page. If ${it(device)} is already allowed there, open Windows Settings › Privacy & `
          + `security › ${device === "camera" ? "Camera" : "Microphone"} and turn on access, including `
          + "“Let desktop apps access”, for the browser.",
      };
    case "NotFoundError":
    case "DevicesNotFoundError":
      return {
        code: "not-found",
        title: `No ${device} found`,
        detail: `Plug in a ${device === "camera" ? "webcam" : "headset or microphone"}, or check that ${it(device)} is not `
          + "disabled in Windows Settings › System › Sound (or Bluetooth & devices › Cameras).",
      };
    case "NotReadableError":
    case "TrackStartError":
    case "AbortError":
      return {
        code: "in-use",
        title: `Your ${device} is being used by another app`,
        detail: "Close Teams, Zoom, the Camera app or other browser tabs that might be using it, then try again.",
      };
    case "OverconstrainedError":
    case "ConstraintNotSatisfiedError":
      return {
        code: "unplugged",
        title: `The chosen ${device} is not available`,
        detail: "It may have been unplugged. Pick another one from the list below.",
      };
    default:
      return {
        code: "unknown",
        title: `Could not start the ${device}`,
        detail: (err instanceof Error && err.message) ? err.message : "Try reloading the page, or pick another device.",
      };
  }
}

/** The track exists but the operating system sends no sound (seen when Windows
 * mutes the microphone, e.g. with the laptop's mic-mute key). */
export function mutedMicProblem(label = "Your microphone"): MediaProblem {
  return {
    code: "muted",
    title: `${label.replace(/^Default - /, "")} is muted`,
    detail: "Windows is sending silence from it. Press the microphone-mute key on your keyboard (its light turns off), "
      + "or open Windows Settings › System › Sound › Input and unmute it. Or pick another microphone below.",
  };
}

/** Audio is flowing but nothing has been above the noise floor for a while. */
export function silentMicProblem(): MediaProblem {
  return {
    code: "silent",
    title: "We can't hear anything from this microphone",
    detail: "Speak for a moment and watch the level bar. If it stays flat, pick another microphone below; on laptops "
      + "the headset jack and the built-in microphone are listed separately.",
  };
}

/** Frames arrive but are black: usually a closed privacy shutter or a camera-off key. */
export function darkCameraProblem(): MediaProblem {
  return {
    code: "dark",
    title: "Your camera shows a black picture",
    detail: "Slide open the camera's privacy shutter, or press the camera key on your keyboard if it has one. "
      + "Camera feedback needs to see your face; you can also continue without it.",
  };
}
