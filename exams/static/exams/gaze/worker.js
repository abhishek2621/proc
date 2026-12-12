// Classic worker because this pinned MediaPipe runtime loads its WASM glue via importScripts.
self.exports = {};
importScripts("vendor/vision.js");
let detector, features;
const patch = new OffscreenCanvas(24,12).getContext("2d", {willReadFrequently: true});

// Flat, very dark or washed-out eye regions provide little evidence even if the
// mesh predicts plausible points. This cannot identify every kind of occlusion.
function visibleEye(frame, mesh, left, right, top, bottom) {
    const width = (mesh[right].x-mesh[left].x)*frame.width;
    const height = (mesh[bottom].y-mesh[top].y)*frame.height;
    if (width < 7 || height < 2) return false;
    patch.drawImage(frame, mesh[left].x*frame.width, mesh[top].y*frame.height,
        width, height, 0, 0, 24, 12);
    const pixels = patch.getImageData(0,0,24,12).data;
    let sum = 0, squares = 0;
    for (let i=0; i<pixels.length; i+=4) {
        const light = (pixels[i]+2*pixels[i+1]+pixels[i+2])/4;
        sum += light;
        squares += light*light;
    }
    const count = pixels.length/4, mean = sum/count;
    return mean > 12 && mean < 245 && squares/count-mean*mean > 36;
}
self.onmessage = async ({data}) => {
    const frame = data.frame;
    try {
        if (!frame) {
            postMessage({stage: "Loading eye detection model…"});
            ({features} = await import("./estimate.js?v=gaze-5"));
            const {FilesetResolver, FaceLandmarker} = self.exports;
            const base = new URL("vendor/", location.href);
            const files = data.fallback ? {
                wasmLoaderPath: new URL("wasm/vision_wasm_nosimd_internal.js", base).href,
                wasmBinaryPath: new URL("wasm/vision_wasm_nosimd_internal.wasm", base).href,
            } : await FilesetResolver.forVisionTasks(new URL("wasm", base).href);
            detector = await FaceLandmarker.createFromOptions(files, {
                baseOptions: {modelAssetPath: new URL("face_landmarker.task", base).href, delegate: "CPU"},
                runningMode: "VIDEO", numFaces: 2, outputFaceBlendshapes: true,
                outputFacialTransformationMatrixes: true,
            });
            postMessage({ready: true});
            return;
        }
        const result = detector.detectForVideo(frame, data.time);
        const mesh = result.faceLandmarks[0];
        const points = data.debug && mesh ? [33,133,468,362,263,473].map(i => [mesh[i].x,mesh[i].y]) : [];
        let sample = features(result, frame.width, frame.height);
        if (sample && (!visibleEye(frame,mesh,33,133,159,145) || !visibleEye(frame,mesh,362,263,386,374))) {
            sample = null;
        }
        postMessage({sample, points, faceCount: result.faceLandmarks?.length ?? 0});
    } catch (error) {
        postMessage({error: error.message || "Landmark processing unavailable"});
    } finally { frame?.close(); }
};
