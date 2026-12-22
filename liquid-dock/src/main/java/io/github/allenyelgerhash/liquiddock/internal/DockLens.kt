/*
 * Copyright 2025 Kyant
 * Modifications Copyright 2026 allenyelger-hash
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     https://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
// Contains adaptations of the upstream runtime shader effect. See NOTICE.
package io.github.allenyelgerhash.liquiddock.internal

import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.isUnspecified
import androidx.compose.ui.unit.dp
import com.kyant.backdrop.BackdropEffectScope
import com.kyant.backdrop.effects.blur
import com.kyant.backdrop.effects.lens
import com.kyant.backdrop.effects.runtimeShaderEffect
import com.kyant.backdrop.effects.vibrancy
import com.kyant.backdrop.highlight.Highlight
import com.kyant.backdrop.isRuntimeShaderSupported
import kotlin.math.ceil

// Numeric bounds of the lens shaders' content samples: the farthest probe is the refraction
// shader's rim environment sample at 0.043 * baseHeight outside the lens outline; the label
// shader's masked samples stay inside the outline. 0.065 keeps ~50% headroom while cutting
// the padded destination layer area by ~30-40% compared with the old 0.22 / 0.25 ratios.
private const val DockLensSamplePadding = 0.065f

/**
 * Shared backdrop for the base bar and circular action button. A fine crest rolls into
 * an illuminated bevel above and below, with a dark grazing edge at the sides.
 */
internal fun BackdropEffectScope.dockBaseGlass(
    pressProgress: Float = 0f,
    pillCenter: Offset = Offset(-10000f, -10000f),
    pillHalfSize: Offset = Offset.Zero,
    glassMix: Float = 0f,
    bubbleCenterX: Float = 0f,
    drawSelectionPill: Boolean = true,
) {
    if (size.isUnspecified || size.width <= 0f || size.height <= 0f) return
    val runtimeShaderSupported = isRuntimeShaderSupported()
    val height = size.height
    // The shader path adds its own fine surface detail; a slightly tighter source blur
    // avoids spending bandwidth on a broad kernel that the optical pass subsequently sharpens.
    val blurRatio = if (runtimeShaderSupported) 0.085f else 0.118f
    // Fold API 33+ vibrancy into DockBaseGlassShader to avoid a separate ColorFilter RenderEffect.
    // Keep the library effect on the non-shader fallback path.
    if (!runtimeShaderSupported) vibrancy()
    blur(height * blurRatio)
    lens(height * 0.205f, height * 0.28f, depthEffect = true)
    // Backdrop 2.0.1 rounds layer.topLeft with toInt() while translating by float padding;
    // ceiling to an integer eliminates subpixel L/R & T/B contour drift (incl. API 31-32 blur).
    if (padding > 0f) {
        padding = ceil(padding)
    }
    if (!runtimeShaderSupported) return
    runtimeShaderEffect("DockAdaptiveBaseGlass", DockBaseGlassShader, "content") {
        setFloatUniform("size", size.width, size.height)
        setFloatUniform("offset", -padding, -padding)
        setFloatUniform("density", density)
        setFloatUniform("pressProgress", pressProgress.coerceIn(0f, 1.5f))
        setFloatUniform("glassMix", glassMix.coerceIn(0f, 1f))
        setFloatUniform("bubbleCenterX", bubbleCenterX)
        setFloatUniform("pillCenter", pillCenter.x, pillCenter.y)
        setFloatUniform("pillHalfSize", pillHalfSize.x, pillHalfSize.y)
        setFloatUniform("showRestPill", if (drawSelectionPill) 1f else 0f)
    }
}

/** M3 concave refraction and material over the captured page and label-free base. */
internal fun BackdropEffectScope.dockLens(
    glassMix: Float,
    baseHeight: Float,
    baseCenter: Offset,
    baseHalfSize: Offset,
) {
    if (!isRuntimeShaderSupported() || size.isUnspecified || size.width <= 0f || size.height <= 0f) return
    padding = ceil(maxOf(padding, baseHeight * DockLensSamplePadding))
    runtimeShaderEffect("DockM3Refraction", DockRefractionShader, "content") {
        setFloatUniform("size", size.width, size.height)
        setFloatUniform("origin", padding + size.width / 2f, padding + size.height / 2f)
        setFloatUniform("glassMix", glassMix)
        setFloatUniform("baseHeight", baseHeight)
        setFloatUniform("baseCenter", baseCenter.x, baseCenter.y)
        setFloatUniform("baseHalfSize", baseHalfSize.x, baseHalfSize.y)
    }
}

/** M3 convex fold and opposite chiral tangent for the transparent label capture. */
internal fun BackdropEffectScope.dockLabelLens(
    glassMix: Float,
    baseHeight: Float,
    slotOrigin: Float,
    slotStep: Float,
    tabsCount: Int,
) {
    if (!isRuntimeShaderSupported() || size.isUnspecified || size.width <= 0f || size.height <= 0f) return
    padding = ceil(maxOf(padding, baseHeight * DockLensSamplePadding))
    runtimeShaderEffect("DockM3LabelRefraction", DockLabelRefractionShader, "content") {
        setFloatUniform("size", size.width, size.height)
        setFloatUniform("origin", padding + size.width / 2f, padding + size.height / 2f)
        setFloatUniform("glassMix", glassMix)
        setFloatUniform("baseHeight", baseHeight)
        setFloatUniform("slotOrigin", slotOrigin)
        setFloatUniform("slotStep", slotStep)
        setFloatUniform("lastSlot", (tabsCount - 1).toFloat())
    }
}

// Globally C-infinity G2 continuous capsule SDF and smooth 3D outward gradient.
// Exactly degenerates to a Euclidean circle when halfSize.x == halfSize.y (LiquidButton),
// aligns sdG2Capsule == 0 to Kyant's Capsule() (Continuous) cubic Bezier outline within 0.06dp RMS,
// and provides smooth continuous curvature across the entire capsule crown and oblique shoulders.
private const val DockG2CapsuleSDF = """
float sdG2Capsule(float2 p, float2 halfSize) {
    float a = halfSize.x;
    float b = halfSize.y;
    if (abs(a - b) < 0.01) {
        return length(p) - min(a, b);
    }
    if (a < b) {
        float Lv = b - a;
        float sigV = min(0.26 * a, Lv);
        float uv = abs(p.y) - Lv;
        float spV = 0.5 * (uv + sqrt(uv * uv + sigV * sigV));
        float s0V = 0.5 * (-Lv + sqrt(Lv * Lv + sigV * sigV));
        float sEndV = max(0.5 * (a + sqrt(a * a + sigV * sigV)) - s0V, 0.0001);
        float qy = max(spV - s0V, 0.0) * (a / sEndV);
        return length(float2(p.x, qy)) - a;
    }
    float L = a - b;
    float sigma = min(0.26 * b, L);
    float u = abs(p.x) - L;
    float splus = 0.5 * (u + sqrt(u * u + sigma * sigma));
    float s0 = 0.5 * (-L + sqrt(L * L + sigma * sigma));
    float sEnd = max(0.5 * (b + sqrt(b * b + sigma * sigma)) - s0, 0.0001);
    float qx = max(splus - s0, 0.0) * (b / sEnd);
    return length(float2(qx, p.y)) - b;
}

// Intentionally uses a wider smoothing radius (0.58 vs 0.26 in sdG2Capsule) so optical surface
// normals rotate smoothly across the rounded shoulders without altering the 0.06dp silhouette contour.
float2 gradG2Capsule(float2 p, float2 halfSize) {
    float a = halfSize.x;
    float b = halfSize.y;
    if (abs(a - b) < 0.01) {
        float len = length(p);
        if (len > 0.0001) {
            return p / len;
        }
        return float2(0.0, mix(-1.0, 1.0, step(0.0, p.y)));
    }
    if (a < b) {
        float Lv = b - a;
        float sigV = min(0.58 * a, Lv);
        float uv = abs(p.y) - Lv;
        float rootV = sqrt(uv * uv + sigV * sigV);
        float spV = 0.5 * (uv + rootV);
        float dsDv = 0.5 * (1.0 + uv / max(rootV, 0.0001));
        float s0V = 0.5 * (-Lv + sqrt(Lv * Lv + sigV * sigV));
        float sEndV = max(0.5 * (a + sqrt(a * a + sigV * sigV)) - s0V, 0.0001);
        float scaleV = a / sEndV;
        float qy = max(spV - s0V, 0.0) * scaleV;
        float rv = max(length(float2(p.x, qy)), 0.0001);
        float gxV = p.x / rv;
        float gyV = (qy / rv) * scaleV * dsDv * mix(-1.0, 1.0, step(0.0, p.y));
        float gnV = max(length(float2(gxV, gyV)), 0.0001);
        return float2(gxV / gnV, gyV / gnV);
    }
    float L = a - b;
    float sigma = min(0.58 * b, L);
    float u = abs(p.x) - L;
    float rootU = sqrt(u * u + sigma * sigma);
    float splus = 0.5 * (u + rootU);
    float dsDu = 0.5 * (1.0 + u / max(rootU, 0.0001));
    float s0 = 0.5 * (-L + sqrt(L * L + sigma * sigma));
    float sEnd = max(0.5 * (b + sqrt(b * b + sigma * sigma)) - s0, 0.0001);
    float scale = b / sEnd;
    float qx = max(splus - s0, 0.0) * scale;
    float r = max(length(float2(qx, p.y)), 0.0001);
    float gx = (qx / r) * scale * dsDu * mix(-1.0, 1.0, step(0.0, p.x));
    float gy = p.y / r;
    float gn = max(length(float2(gx, gy)), 0.0001);
    return float2(gx / gn, gy / gn);
}"""

private const val DockSrgbTransfer = """
float3 decodeSrgb(float3 c) {
    return mix(c / 12.92, pow((c + 0.055) / 1.055, float3(2.4)), step(0.04045, c));
}

float3 encodeSrgb(float3 c) {
    c = max(c, 0.0);
    return mix(c * 12.92, 1.055 * pow(c, float3(1.0 / 2.4)) - 0.055, step(0.0031308, c));
}"""

// Shared luminance-adaptive dark selection tint (in encoded sRGB) so the static base pill and the
// morphing foreground lens match across sRGB, wide-gamut, and linear working color spaces.
private const val DockSelectionTint = """
float3 applySelectionTint(float3 rgb, float weight) {
    if (weight <= 0.001) return rgb;
    float baseLuma = dot(rgb, float3(0.2126, 0.7152, 0.0722));
    float pillAlpha = mix(0.450, 0.245, smoothstep(0.16, 0.55, baseLuma)) * weight;
    return rgb * (1.0 - pillAlpha);
}"""

// Equivalent to Backdrop's colorControls(saturation = 1.5f) ColorMatrix.
private const val DockVibrancy = """
float3 applyDockVibrancy(float3 rgb) {
    float luma = dot(rgb, float3(0.213, 0.715, 0.072));
    return mix(float3(luma), rgb, 1.5);
}"""

private val DockBaseGlassShader = """
uniform shader content;
uniform float2 size;
uniform float2 offset;
uniform float density;
uniform float pressProgress;
uniform float glassMix;
uniform float bubbleCenterX;
uniform float2 pillCenter;
uniform float2 pillHalfSize;
uniform float showRestPill;
$DockG2CapsuleSDF
$DockSrgbTransfer
$DockSelectionTint
$DockVibrancy

half4 main(float2 coord) {
    half4 c = content.eval(coord);
    float2 halfSize = size * 0.5;
    float2 p = coord + offset - halfSize;
    float safeDensity = max(density, 1.0);
    float bSd = sdG2Capsule(p, halfSize);
    float depth = max(-bSd, 0.0);
    float depthDp = depth / safeDensity;
    float2 normal = gradG2Capsule(p, halfSize);

    // 1. Uniform affine frosted glass transmittance + ambient scatter across the whole bar.
    float pPress = clamp(pressProgress, 0.0, 1.0);
    float tau = mix(0.646, 0.732, pPress);
    float scatter = mix(0.058, 0.092, pPress);

    float3 rgb = applyDockVibrancy(float3(c.rgb)) * tau + float3(scatter);

    // 2. Keep a crisp hairline grazing contour at the sides (late-onset quadratic shadow depth so
    //    elev 30..45 deg shoulders stay clean while the 0 deg equator recovers in <0.9dp) and a
    //    symmetric two-lobe Fresnel crest with a C1 soft-knee highlight shoulder (no bright clipping plateau).
    float absNy = abs(normal.y);
    float ny2 = normal.y * normal.y;
    float sideTurn = 1.0 - absNy;
    float luma = dot(rgb, float3(0.2126, 0.7152, 0.0722));
    if (glassMix > 0.001) {
        float wGlow = clamp((luma - 0.25) / 0.45, 0.0, 1.0);
        float sigmaX = mix(0.536, 0.937, wGlow) * max(size.y, 1.0);
        float chord = (p.x - bubbleCenterX) / sigmaX;
        float chroma = max(rgb.r, max(rgb.g, rgb.b)) - min(rgb.r, min(rgb.g, rgb.b));
        float protection = 1.0 - 0.45 * clamp(chroma / (60.0 / 255.0), 0.0, 1.0);
        // Press transmission already lifts the base. Leave the local halo a small
        // additive budget because the lens also scatters light over this capture.
        float halo = (mix(2.0, 5.0, wGlow) / 255.0) * exp(-0.5 * chord * chord);
        rgb += min(float3(halo * glassMix * protection), max(1.0 - rgb, 0.0) * 0.65);
    }
    float bright = smoothstep(0.24, 0.86, luma);
    float veryBright = smoothstep(0.56, 0.84, luma);
    float sideFacing = (1.0 - ny2) * smoothstep(0.10, 0.60, sideTurn);
    float shadowDepthDp = mix(0.18, 0.30, sideFacing * sideFacing);
    float grazeStr = mix(mix(0.96, 0.27, bright), 0.11, veryBright);
    float grazing = grazeStr * sideFacing * exp(-depthDp / shadowDepthDp);
    rgb *= 1.0 - grazing;

    // Monotonic edge0 < edge1 across the equator (no GPU UB, C1 smooth).
    float upper = 1.0 - smoothstep(-0.25, 0.25, normal.y);
    float crownLobe = exp(-sideTurn / 0.038);
    float angular = ny2 * (0.56 + 0.44 * crownLobe);

    // 0.32dp crown locus stays density-consistent across 3.0x and 3.5x pixel grids.
    float crestPeakDp = 0.32 + 0.0110 * (size.y / safeDensity) * sideTurn;
    float crestDepthDp = (depthDp - crestPeakDp) / mix(1.0, 0.64, sideTurn);
    float crest = smoothstep(-0.44, 0.0, crestDepthDp) * exp(-max(crestDepthDp, 0.0) / 0.38);
    float crestBoost = mix(1.0, 1.50, bright);
    float3 rawCrest = float3(mix(0.495, 0.528, pPress) * mix(0.93, 1.04, upper) * crestBoost * crest * angular);
    float3 headroom = max(float3(1.0) - rgb, float3(0.0));
    float3 knee = headroom * 0.56;
    float3 excess = max(rawCrest - knee, float3(0.0));
    float3 rem = max(headroom - knee, float3(0.0001));
    float3 crestAdd = min(rawCrest, knee) + rem * (1.0 - exp(-excess / rem));

    float relativeDepth = depth / max(size.y, 1.0);
    float bevel = smoothstep(0.005, 0.023, relativeDepth) *
        (1.0 - smoothstep(0.036, mix(0.088, 0.092, upper), relativeDepth));
    float bevelLight = mix(0.039, 0.046, upper) * ny2 * bevel;
    rgb = mix(rgb, float3(1.0), bevelLight) + crestAdd;

    // 3. Per-pixel luminance-adaptive resting dark selection capsule (beneath white tab glyphs),
    //    drawn only when the foreground lens is unmounted so active transitions tint the moving
    //    lens contour directly without a detached rest-sized oval underneath.
    if (showRestPill > 0.5 && pillHalfSize.x > 1.0 && pillHalfSize.y > 1.0) {
        float pillSd = sdG2Capsule(p - pillCenter, pillHalfSize);
        float pillMask = 1.0 - smoothstep(-0.80, 0.80, pillSd);
        if (pillMask > 0.001) {
            float3 srgb = encodeSrgb(toLinearSrgb(clamp(rgb, 0.0, 1.0)));
            rgb = fromLinearSrgb(decodeSrgb(applySelectionTint(srgb, pillMask)));
        }
    }

    return half4(half3(clamp(rgb, 0.0, 1.0)), c.a);
}"""

private val DockM3Coordinates = """
uniform shader content;
uniform float2 size;
uniform float2 origin;
uniform float glassMix;
uniform float baseHeight;
$DockG2CapsuleSDF

float gaussian(float x) { return exp(-0.5 * x * x); }
float safePow(float x, float exponent) { return pow(max(x, 0.0), exponent); }

float contactTrench(float sdf, float nx, float h, float wL) {
    float crown = 0.50 - 0.02 * wL;
    float angular = crown + (1.0 - crown) * safePow(abs(nx), 1.45);
    return gaussian(sdf / (0.0062 * h)) * angular;
}

$DockSrgbTransfer

float4 sampleSrgb(float2 p) {
    float4 c = float4(content.eval(p + origin));
    // The lens target layer includes transparent padding outside the base capsule.
    // A zero-alpha sample always returns zero (the final multiply is by c.a), so skip
    // the three decode/encode pow chains before paying for color-space transfers.
    if (c.a == 0.0) return float4(0.0);
    return float4(encodeSrgb(toLinearSrgb(c.rgb / max(c.a, 0.00001))) * c.a, c.a);
}

half4 outputSrgb(float3 rgb, float a) {
    return half4(half3(fromLinearSrgb(decodeSrgb(clamp(rgb / max(a, 0.00001), 0.0, 1.0))) * a), half(a));
}
"""

// Nine normalized Gaussian spectral nodes with alternating radial/tangential pairing (18 taps)
// to eliminate discrete fringe banding across thin strokes and badges at the curved arcs.
private const val DockM3LabelSpectrum = """
float4 spectrum9(float2 p, float2 dispersion, float2 n, float2 tangent, float psfR, float psfT) {
    float2 oPos = n * psfR + tangent * psfT;
    float2 oNeg = n * psfR - tangent * psfT;
    float3 w0 = float3(0.1764, 0.0082, 0.0001);
    float3 w1 = float3(0.2627, 0.0375, 0.0008);
    float3 w2 = float3(0.2647, 0.1107, 0.0055);
    float3 w3 = float3(0.1805, 0.2119, 0.0260);
    float3 w4 = float3(0.0833, 0.2634, 0.0833);
    float3 w5 = w3.bgr;
    float3 w6 = w2.bgr;
    float3 w7 = w1.bgr;
    float3 w8 = w0.bgr;
    float4 s0 = grazing(p - dispersion, oPos);
    float4 s1 = grazing(p - 0.75 * dispersion, oNeg);
    float4 s2 = grazing(p - 0.50 * dispersion, oPos);
    float4 s3 = grazing(p - 0.25 * dispersion, oNeg);
    float4 s4 = grazing(p, oPos);
    float4 s5 = grazing(p + 0.25 * dispersion, oNeg);
    float4 s6 = grazing(p + 0.50 * dispersion, oPos);
    float4 s7 = grazing(p + 0.75 * dispersion, oNeg);
    float4 s8 = grazing(p + dispersion, oPos);
    float3 rgb = w0 * s0.rgb + w1 * s1.rgb + w2 * s2.rgb + w3 * s3.rgb + w4 * s4.rgb +
        w5 * s5.rgb + w6 * s6.rgb + w7 * s7.rgb + w8 * s8.rgb;
    float3 coverage = w0 * s0.a + w1 * s1.a + w2 * s2.a + w3 * s3.a + w4 * s4.a +
        w5 * s5.a + w6 * s6.a + w7 * s7.a + w8 * s8.a;
    return float4(rgb, max(coverage.r, max(coverage.g, coverage.b)));
}
"""

private val DockRefractionShader = """
$DockM3Coordinates
$DockSelectionTint
uniform float2 baseCenter;
uniform float2 baseHalfSize;

float4 grazing(float2 p, float2 psf) {
    return (sampleSrgb(p - psf) + sampleSrgb(p + psf)) * 0.5;
}
// Integrate each normalized spectral node across a pair of grazing rays. The
// second-order term follows the surface as wavelength varies across the pupil.
float4 spectralPair(float2 p, float2 linear, float2 bend, float node, float2 aperture) {
    return grazing(p + node * (linear + node * bend), aperture + (node / 6.0) * bend);
}

float4 spectrum7(float2 p, float2 linear, float2 bend, float2 radial, float2 tangential) {
    float2 oPos = radial + tangential;
    float2 oNeg = radial - tangential;
    p += bend / 144.0;
    float3 w0 = float3(0.2173, 0.0110, 0.0001);
    float3 w1 = float3(0.3534, 0.0752, 0.0024);
    float3 w2 = float3(0.2869, 0.2386, 0.0236);
    float3 w3 = float3(0.1163, 0.3504, 0.1163);
    float3 w4 = w2.bgr;
    float3 w5 = w1.bgr;
    float3 w6 = w0.bgr;
    float4 s0 = spectralPair(p, linear, bend, -1.0, oPos);
    float4 s1 = spectralPair(p, linear, bend, -0.6667, oNeg);
    float4 s2 = spectralPair(p, linear, bend, -0.3333, oPos);
    float4 s3 = spectralPair(p, linear, bend, 0.0, oNeg);
    float4 s4 = spectralPair(p, linear, bend, 0.3333, oPos);
    float4 s5 = spectralPair(p, linear, bend, 0.6667, oNeg);
    float4 s6 = spectralPair(p, linear, bend, 1.0, oPos);
    float3 rgb = w0 * s0.rgb + w1 * s1.rgb + w2 * s2.rgb + w3 * s3.rgb +
        w4 * s4.rgb + w5 * s5.rgb + w6 * s6.rgb;
    float3 coverage = w0 * s0.a + w1 * s1.a + w2 * s2.a + w3 * s3.a +
        w4 * s4.a + w5 * s5.a + w6 * s6.a;
    return float4(rgb, max(coverage.r, max(coverage.g, coverage.b)));
}

float dockLuma(float h) {
    float x = clamp(-baseCenter.x, -baseHalfSize.x + 0.57 * h, baseHalfSize.x - 0.57 * h);
    float2 c = baseCenter + float2(x, 0.0);
    float3 local = sampleSrgb(c).rgb +
        sampleSrgb(c + float2(-0.38, 0.12) * h).rgb +
        sampleSrgb(c + float2( 0.38,-0.12) * h).rgb +
        sampleSrgb(c + float2( 0.00, 0.25) * h).rgb +
        sampleSrgb(c + float2( 0.00,-0.25) * h).rgb;
    return dot(local * 0.2, float3(0.2126, 0.7152, 0.0722));
}

half4 main(float2 coord) {
    float2 p = coord - origin;
    float a = glassMix;
    float h = max(baseHeight, 1.0);
    float2 halfSize = 0.5 * size;
    float sdf = sdG2Capsule(p, halfSize);
    float2 n = gradG2Capsule(p, halfSize);
    float2 tangent = float2(n.y, -n.x);
    float d = max(0.0, -sdf);
    float2 dv = n * max(min(halfSize.x, halfSize.y) + sdf, 0.0);

    float uBgR = clamp(1.0 - d / (0.128 * h), 0.0, 1.0);
    float2 src = p + dv * (0.1221 * a * (1.0 - uBgR * uBgR));
    float uBgD = 1.0 - smoothstep(0.070 * h, 0.128 * h, d);
    float strength = uBgD * clamp(4.0 * a, 0.0, 1.0);
    float bevelCrown = smoothstep(0.45, 0.88, abs(n.y));
    // Mirror the grazing incidence by hemisphere so the upper and lower crowns share
    // one 180-degree rotationally symmetric dispersion path once lifted above the bar.
    float hemi = n.y > 0.0 ? -1.0 : 1.0;
    float liftedReturn = smoothstep(0.030 * h, 0.070 * h, halfSize.y - baseHalfSize.y) * bevelCrown;
    float slope = abs(n.x);
    float2 incident = hemi * normalize(float2(1.0, 0.07));
    float incidence = dot(incident, n);
    float primaryWeight = mix(0.96, 0.50, bevelCrown) * (1.0 - liftedReturn);
    float2 baseDisp = (-0.001 * n - mix(0.0175, 0.042, bevelCrown) * tangent) * (h * a * uBgD);
    float4 refracted = sampleSrgb(src);
    if (strength * primaryWeight > 0.001) {
        float4 spectral = spectrum7(src, baseDisp, float2(0.0),
            n * (0.0058 * h * strength), tangent * (0.0074 * h * strength));
        refracted = mix(refracted, spectral, primaryWeight * strength);
    }

    float3 refr = refracted.rgb / max(refracted.a, 0.00001);
    float refrAlpha = refracted.a;

    // A shallow radial bevel fold disperses compressed crowns (outer cyan, inner amber).
    // As the capsule lifts clear of the bar, both crowns transition smoothly into the
    // same curvature-bounded returning ray family and rejoin the meniscus across each crossing.
    float uRim = 1.0 - smoothstep(0.012 * h, 0.048 * h, d);
    float rimCoverage = a * smoothstep(0.0, 0.006 * h, d);
    float crownGate = rimCoverage * bevelCrown * max(uRim, liftedReturn * uBgD);
    if (crownGate > 0.0) {
        float rimFold = 0.011 * h * a * uRim;
        float2 rimSrc = p - rimFold * n;
        float radial = 0.032 * (1.0 - smoothstep(0.14, 0.40, slope)) * uRim;
        float2 rimDisp = (-radial * n - 0.030 * uRim * tangent) * (h * a);
        float2 radialAperture = rimDisp / 12.0;
        float2 angularAperture = tangent * (0.004 * h * uRim);
        float rimBlend = 0.90 * rimCoverage * uRim * bevelCrown;
        float2 bend = float2(0.0);
        if (liftedReturn > 0.0) {
            float2 surface = p + d * n;
            float clearance = min(sdG2Capsule(surface - baseCenter, baseHalfSize), 0.085 * h);
            float knee = 0.006 * h;
            float gap = 0.5 * (clearance + sqrt(clearance * clearance + knee * knee));

            // Estimate the curvature across the pupil from the actual G2 contour.
            float span = 0.16 * h;
            float2 stepT = span * tangent;
            float sag = max(0.0, 0.5 * (sdG2Capsule(p + stepT, halfSize)
                + sdG2Capsule(p - stepT, halfSize)) - sdf);
            float curvature = 2.0 * sag / (span * span);
            // A tangential excursion s needs curvature*s²/2 of glass. Limit the
            // two edges of the oblique pupil by the available depth at this pixel.
            float offsetRatio = -0.80 * dot(incident, tangent);
            float2 ends = float2(offsetRatio - 1.0, offsetRatio + 1.0);
            ends *= inversesqrt(1.0 + sag * ends * ends / max(d, 0.0001 * h));
            float fraction = 0.5 * (ends.y - ends.x);
            float offset = 0.5 * (ends.y + ends.x) * span;

            // At arc distance s the surface turns inward by curvature*s²/2.
            // Its reflected direction also turns: differentiate reflect(incident, n)
            // along the same arc, with dn/ds = curvature*tangent.
            float path = 0.73 * d;
            float2 reflected = reflect(incident, n);
            float2 turn = -2.0 * curvature * (dot(incident, tangent) * n + incidence * tangent);
            float2 sweep = tangent + path * turn;
            float2 chief = surface + float2(0.0, hemi * gap) + path * reflected
                + offset * (sweep - 0.5 * curvature * offset * n);
            float2 linear = -span * fraction * (sweep - curvature * offset * n);
            // Rejoin the meniscus continuously across both strong and weak rail crossings so
            // neither intersection drops to neutral white, while weighting intensity by whether
            // the reflected grazing ray turns inward toward the bar.
            float projectedSpan = max(abs(tangent.y) * span * fraction, knee);
            float rejoin = 1.0 - smoothstep(-projectedSpan, projectedSpan, clearance);
            float inwardShare = smoothstep(-0.65, 0.65, hemi * reflected.y);
            rimSrc = mix(rimSrc, mix(mix(p, chief, a), src, rejoin), liftedReturn);
            rimDisp = mix(rimDisp, mix(a * linear, baseDisp, rejoin), liftedReturn);
            bend = -a * liftedReturn * (1.0 - rejoin) * sag * fraction * fraction * n;
            radialAperture = mix(radialAperture, rimDisp / 12.0, liftedReturn);
            float angularWidth = 0.10;
            float2 acrossLight = float2(-incident.y, incident.x);
            float2 returnAperture = a * path * angularWidth * reflect(acrossLight, n);
            float2 joinAperture = n * (0.0078 * h * a * uBgD);
            angularAperture = mix(angularAperture, mix(returnAperture, joinAperture, rejoin), liftedReturn);
            float pupil = gaussian((abs(incidence) - 0.31) / 0.125);
            float returnWeight = rimCoverage * smoothstep(0.025, 0.17, slope) * uBgD
                * gaussian(d / (0.12 * h)) * pupil * fraction;
            float sideReturn = mix(0.68, 0.98, inwardShare);
            float sideJoin = mix(0.58, 0.96, inwardShare);
            rimBlend = mix(rimBlend,
                mix(sideReturn * returnWeight, sideJoin * rimCoverage * uBgD, rejoin),
                liftedReturn);
        }
        if (rimBlend > 0.001) {
            float4 rimSample = spectrum7(rimSrc, rimDisp, bend, radialAperture, angularAperture);
            float3 rimBase = rimSample.rgb / max(rimSample.a, 0.00001);
            float3 rimDelta = rimBase - refr;
            // Beyond the shallow fold, carry only the chroma back to the primary rail.
            // A second luminance image here would draw a spur across the dark overhang.
            float lumaDelta = dot(rimDelta, float3(0.2126, 0.7152, 0.0722));
            refr = clamp(refr + rimBlend * (rimDelta - (1.0 - uRim) * lumaDelta), 0.0, 1.0);
            refrAlpha = mix(refrAlpha, rimSample.a, rimBlend * uRim);
        }
    }

    float wL = smoothstep(0.35, 0.70, dockLuma(h));
    float dockSd = sdG2Capsule(p - baseCenter, baseHalfSize);
    float inside = clamp((0.0151 * h - (dockSd + 0.0559 * h)) / (0.0301 * h), 0.0, 1.0);
    float uBev = clamp(1.0 - d / (0.1720 * h), 0.0, 1.0);
    float low = min(refr.r, min(refr.g, refr.b));
    float darkMask = 1.0 - smoothstep(64.0 / 255.0, 115.0 / 255.0, low);
    float chroma = max(refr.r, max(refr.g, refr.b)) - low;
    float protection = 1.0 - 0.70 * clamp(chroma / 0.30, 0.0, 1.0);
    // The source already contains the pressed base and its proximity halo.
    float darkLift = (2.0 / 255.0) * (1.0 - wL) * darkMask;
    float forwardScatter = 0.06 * wL * (1.0 - 0.55 * uBev);
    float3 body = refr + (darkLift + (1.0 - refr) * forwardScatter) * a * protection * inside;
    body = mix(body, float3(68.0 / 255.0), 0.056 * a * (1.0 - inside));
    body *= 1.0 - 0.095 * a * safePow(uBev, 1.25) * (0.25 + 0.75 * safePow(abs(n.x), 1.15));
    // Morph the full active capsule volume directly between the resting dark selection tint
    // and clear liquid glass across the entire [0, 1] glassMix range while letting the outer
    // specular ridge sit cleanly over the darkening interior.
    body = applySelectionTint(body, 1.0 - clamp(a, 0.0, 1.0));

    // The neutral specular ridge follows the crown behind the contact trench.
    float dRim = d - 0.0138 * h;
    float rimMask = smoothstep(0.0045 * h, 0.0108 * h, d);
    float core = gaussian(dRim / (0.0072 * h)) * rimMask;
    float skirt = 0.14 * gaussian(max(dRim, 0.0) / (0.013 * h)) * rimMask;
    float fRim = core + skirt;
    float up = -n.y;
    float crownMask = smoothstep(0.35, 0.72, abs(up));
    if (fRim * crownMask > 0.001) {
        float studio = safePow(abs(up), 3.1) * crownMask;
        float vertBias = mix(0.88, 1.12, 0.5 + 0.5 * up);
        float gain = ((92.0 - 34.0 * wL) / 255.0) * a;
        float4 environment = sampleSrgb(p + 0.0430 * h * n);
        float3 env = clamp(environment.rgb * 1.15 / max(environment.a, 0.00001), 0.0, 1.0);
        float envMix = 0.18 * a * core * crownMask * (0.35 + 0.65 * safePow(abs(up), 1.5));
        body = mix(body, env, envMix);
        float3 rawRim = float3(fRim * gain * studio * vertBias);
        float3 headroom = max(float3(1.0) - body, float3(0.0));
        float3 knee = headroom * 0.65;
        float3 excess = max(rawRim - knee, float3(0.0));
        float3 rem = max(headroom - knee, float3(0.0001));
        body = clamp(body + min(rawRim, knee) + rem * (1.0 - exp(-excess / rem)), 0.0, 1.0);
    }

    // Every optical displacement and shading term above scales directly with `a` and reduces to
    // sampleSrgb(p) tinted at full weight as `a -> 0`, avoiding quadratic (a^2) fade collapse.
    float4 surface = float4(body * refrAlpha, refrAlpha);
    surface.rgb *= 1.0 - (0.42 - 0.14 * wL) * a * contactTrench(sdf, n.x, h, wL);
    return outputSrgb(surface.rgb, surface.a);
}
"""

private val DockLabelRefractionShader = """
$DockM3Coordinates
uniform float slotOrigin;
uniform float slotStep;
uniform float lastSlot;

float4 sampleLabelSrgb(float2 p) {
    float4 c = float4(content.eval(p + origin));
    // The ink capture is mostly empty. Check the actual premultiplied sample before
    // paying for color-space transfers, including the three encodeSrgb pow calls.
    if (c.a == 0.0) return float4(0.0);
    return float4(encodeSrgb(toLinearSrgb(c.rgb / max(c.a, 0.00001))) * c.a, c.a);
}

float4 sampleSlot(float2 p, float slot) {
    float2 anchor = float2(slotOrigin + slot * slotStep, 0.0);
    float2 local = (p - anchor) / (1.0 + 0.1562 * glassMix);
    float halfWidth = abs(slotStep) * 0.5;
    float mask = 1.0 - smoothstep(halfWidth - 0.55, halfWidth + 0.55, abs(local.x));
    return mask > 0.0 ? sampleLabelSrgb(anchor + local) * mask : float4(0.0);
}

float4 sampleLabels(float2 p) {
    if (glassMix <= 0.001) return sampleLabelSrgb(p);
    float slot = (p.x - slotOrigin) / slotStep;
    float left = floor(slot);
    float k0 = clamp(left, 0.0, lastSlot);
    float k1 = clamp(left + 1.0, 0.0, lastSlot);
    // Keep the outside half of the first/last slot open for badge and label overflow.
    if (k0 == k1 && abs(slot - k0) > 0.5) {
        float2 anchor = float2(slotOrigin + k0 * slotStep, 0.0);
        return sampleLabelSrgb(anchor + (p - anchor) / (1.0 + 0.1562 * glassMix));
    }
    float4 first = sampleSlot(p, k0);
    return k0 == k1 ? first : max(first, sampleSlot(p, k1));
}

float4 grazing(float2 p, float2 psf) {
    return (sampleLabels(p - psf) + sampleLabels(p + psf)) * 0.5;
}
$DockM3LabelSpectrum

half4 main(float2 coord) {
    float2 p = coord - origin;
    float a = glassMix;
    float h = max(baseHeight, 1.0);
    float2 halfSize = size * 0.5;
    float sdf = sdG2Capsule(p, halfSize);
    float2 n = gradG2Capsule(p, halfSize);
    float2 tangent = float2(n.y, -n.x);
    float d = max(0.0, -sdf);
    float u = clamp(1.0 - d / (0.2257 * h), 0.0, 1.0);
    float fold = 0.1694 * h * a * safePow(u, 2.19);
    float2 src = p - fold * float2(n.x, 0.84 * n.y);
    float uSpec = safePow(u, 1.15);
    float strength = uSpec * clamp(4.0 * a, 0.0, 1.0);
    float4 label;
    if (strength > 0.01) {
        float2 dispersion = (-0.0032 * n + 0.0260 * tangent) * (h * a * uSpec);
        float4 spectral = spectrum9(src, dispersion, n, tangent, 0.0082 * h * strength, 0.0088 * h * strength);
        float spectralMix = min(strength * 2.5, 1.0);
        // The edge's full-spectrum result replaces the direct sample completely.
        // Only fetch that sample in the inner transition where it still contributes.
        label = spectralMix < 1.0 ? mix(sampleLabels(src), spectral, spectralMix) : spectral;
    } else {
        label = sampleLabels(src);
    }
    if (label.a == 0.0) return half4(0.0);
    // This capture contains only ink. Use the midpoint of the base pass's trench gain.
    return outputSrgb(label.rgb * (1.0 - 0.35 * a * contactTrench(sdf, n.x, h, 0.5)), label.a);
}
"""

internal fun dockRimHighlight(): Highlight? = if (isRuntimeShaderSupported()) {
    null
} else {
    Highlight(width = 0.75.dp, alpha = 0.34f)
}
