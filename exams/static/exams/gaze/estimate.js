// Coordinates use the unmirrored image. Both eyes are measured left-to-right.
export const defaults = Object.freeze({
    sampleMs: 160, staleMs: 650, rearmMs: 1000, settleMs: 500,
    samplesPerPoint: 7, calibrationFrameAgeMs: 1800, sampleWindowMs: 10000, pointHintMs: 12000, stability: 0.12, margin: 0.09,
});

export function features(result, frameWidth, frameHeight) {
    const mesh = result.faceLandmarks?.[0];
    const matrix = result.facialTransformationMatrixes?.[0]?.data;
    if (result.faceLandmarks?.length !== 1 || !matrix || !mesh || mesh.length < 478) return null;
    const blinking = result.faceBlendshapes?.[0]?.categories.some(
        c => c.categoryName.startsWith("eyeBlink") && c.score > 0.45);
    if (blinking) return null;
    function eye(left, right, upper, lower, iris) {
        const points = [left, right, upper, lower, iris].map(i => mesh[i]);
        if (!points.every(p => p && p.x > 0 && p.x < 1 && p.y > 0 && p.y < 1)) return null;
        const [a,b,t,d,i] = points;
        const width = b.x - a.x, height = d.y - t.y;
        if (width * frameWidth < 7 || height * frameHeight < 0.12 * width * frameWidth) return null;
        const x = (i.x-a.x)/width, y = (i.y-t.y)/height;
        return x >= 0 && x <= 1 && y >= -0.15 && y <= 1.15 ? [x,y] : null;
    }
    const a = eye(33,133,159,145,468), b = eye(362,263,386,374,473);
    if (!a || !b || Math.abs(a[0]-b[0]) > 0.23 || Math.abs(a[1]-b[1]) > 0.35) return null;
    const yaw = Math.atan2(matrix[8], matrix[10]);
    const pitch = Math.atan2(-matrix[9], Math.hypot(matrix[8], matrix[10]));
    if (![yaw,pitch].every(Number.isFinite)) return null;
    return [(a[0]+b[0])/2, (a[1]+b[1])/2, yaw, pitch];
}

function median(values) {
    return [...values].sort((a,b) => a-b)[Math.floor(values.length/2)];
}
export function stablePoint(samples) {
    if (samples.length < defaults.samplesPerPoint) return null;
    const middle = samples[0].map((_,i) => median(samples.map(sample => sample[i])));
    // An occasional noisy frame may be discarded, but still require seven
    // coherent, complete observations of both eyes and head pose.
    const inliers = samples.filter(sample =>
        sample.every((value,i) => Math.abs(value-middle[i]) <= defaults.stability/2));
    if (inliers.length < defaults.samplesPerPoint) return null;
    const point = middle.map((_,i) => median(inliers.map(sample => sample[i])));
    const noise = point.slice(0,2).map((value,i) =>
        median(inliers.map(sample => Math.abs(sample[i]-value))));
    return {point, noise};
}

// For a small response, both opposite-edge comparisons must agree and exceed
// the variation measured while the student was looking at each target.
export function calibrationScores(readings) {
    const points = readings.map(reading => reading.point);
    const [,tl,tr,bl,br] = points;
    function score(axis, first, second) {
        const averageScore = Math.abs((first + second) / 2) / 0.035;
        if (first*second <= 0) return averageScore;
        const noise = Math.max(...readings.map(reading => reading.noise[axis]));
        const repeatedScore = Math.min(Math.abs(first), Math.abs(second)) / Math.max(0.012, 3*noise);
        return Math.max(averageScore, repeatedScore);
    }
    return [score(0,tr[0]-tl[0],br[0]-bl[0]), score(1,bl[1]-tl[1],br[1]-tr[1])];
}

export function calibrate(readings) {
    if (calibrationScores(readings).some(score => score < 1)) return null;
    const points = readings.map(reading => reading.point);
    return points[0].map((_,i) => [Math.min(...points.map(p=>p[i])), Math.max(...points.map(p=>p[i]))]);
}

export function classify(sample, bounds) {
    if (!sample || !bounds) return "tracking_unclear";
    // Compare both eye ratios and head angles with the student's calibrated envelope.
    const outside = sample.some((value,i) => {
        const margin = i < 2 ? defaults.margin : 0.30; // radians for head angles
        return value < bounds[i][0]-margin || value > bounds[i][1]+margin;
    });
    return outside ? "possible_look_away" : "on_screen";
}

export class Episode {
    constructor(threshold) { this.threshold = threshold; this.armed = true; this.reset(); }
    reset() { this.last = this.away = this.back = null; }
    observe(state, now) {
        if (this.last !== null && (now <= this.last || now-this.last > defaults.staleMs)) this.reset();
        this.last = now;
        if (state === "tracking_unclear") { this.reset(); return; }
        if (state === "on_screen") {
            this.away = null;
            this.back ??= now;
            if (now-this.back >= defaults.rearmMs) this.armed = true;
            return;
        }
        this.back = null;
        this.away ??= now;
        const duration = Math.floor(now-this.away);
        if (this.armed && duration >= this.threshold) {
            this.armed = false;
            return duration;
        }
    }
}
