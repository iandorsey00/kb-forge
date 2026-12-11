// Render in a fresh sandboxed browser with no network or disk resource requests.
const {readFileSync} = require("node:fs");
const {createRequire} = require("node:module");
const {dirname, join, resolve} = require("node:path");

async function render() {
    const input = JSON.parse(readFileSync(0, "utf8"));
    const started = performance.now();
    function stage(name) {
        if (input.timing) process.stderr.write(`kbforge-render-stage ${name} ${Math.round(performance.now() - started)}\n`);
    }
    const prefix = process.env.KBFORGE_DIAGRAM_DEPS || join(__dirname, "..");
    stage("dependencies-start");
    const local = createRequire(resolve(prefix, "package.json"));
    const puppeteer = local("puppeteer-core").default;
    stage("chrome-launch");
    const browser = await puppeteer.launch({
        executablePath: input.browser, headless: true, pipe: true, timeout: 12000,
        args: ["--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND",
            "--disable-background-networking", "--disable-component-update"],
    });
    try {
        stage("chrome-ready");
        const page = await browser.newPage();
        await page.setRequestInterception(true);
        page.on("request", request => {
            if (/^(data:|about:blank$)/.test(request.url())) return request.continue();
            return request.abort();
        });
        await page.setOfflineMode(true);
        await page.setContent("<!doctype html><meta charset=utf-8>" +
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; ' +
            'style-src \'unsafe-inline\'; img-src data:; font-src data:; base-uri \'none\'; form-action \'none\'">' +
            "<style>html,body {margin:0;padding:0;} img {display:block;}</style>");
        stage("page-ready");
        if (input.kind === "mermaid") {
            const bundle = join(dirname(local.resolve("mermaid")), "mermaid.min.js");
            await page.evaluate(readFileSync(bundle, "utf8"));
            stage("mermaid-ready");
            return await page.evaluate(async ({source, fontCss, fontFamily}) => {
                if (fontCss) {
                    const font = document.createElement("style");
                    font.textContent = fontCss;
                    document.head.append(font);
                    await document.fonts.load('16px "KB Forge Diagram CJK"', source);
                }
                mermaid.initialize({
                    startOnLoad: false, securityLevel: "strict", htmlLabels: false,
                    suppressErrorRendering: true, maxTextSize: 32000, maxEdges: 250,
                    deterministicIds: true, deterministicIDSeed: "kbforge-diagram",
                    fontFamily, look: "classic",
                    themeVariables: {fontFamily},
                });
                const {svg} = await mermaid.render("kbforge-diagram", source);
                // Mermaid can emit legacy xlink attributes without an XML namespace declaration.
                const output = new DOMParser().parseFromString(svg, "text/html").querySelector("svg");
                if (!output) throw new Error("Mermaid did not return an SVG.");
                // Opaque labels keep connecting lines from showing through the text.
                const labels = output.ownerDocument.createElementNS("http://www.w3.org/2000/svg", "style");
                labels.textContent = "#kbforge-diagram .edgeLabel .label rect.background{opacity:1;fill:#fff}";
                output.append(labels);
                return new XMLSerializer().serializeToString(output);
            }, input);
        }
        if (input.kind !== "png") throw new Error("Unknown diagram output.");
        await page.setViewport({width: input.width, height: input.height, deviceScaleFactor: 3});
        await page.evaluate(async ({svg, width, height}) => {
            const image = document.createElement("img");
            image.width = width;
            image.height = height;
            image.src = "data:image/svg+xml;base64," + svg;
            document.body.append(image);
            await image.decode();
            await new Promise(requestAnimationFrame);
        }, input);
        return await page.screenshot({type: "png", encoding: "base64", omitBackground: true});
    } finally {
        stage("chrome-close");
        await browser.close();
        stage("chrome-closed");
    }
}

render().then(result => process.stdout.write(JSON.stringify({result}))).catch(error => {
    const message = error.code === "MODULE_NOT_FOUND"
        ? "Install the locked diagram packages with npm ci and set KBFORGE_DIAGRAM_DEPS."
        : String(error.message || error);
    process.stdout.write(JSON.stringify({error: message.slice(0, 750)}));
    process.exitCode = 1;
});
