// 复用已校验的模拟空表。位置与单位由上传时的各页表头决定。
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';
import {readFileSync} from 'node:fs';
import {addCostSheets} from './project_cost.mjs';

const entry = createRequire(import.meta.url).resolve('@oai/artifact-tool', {paths:[process.argv[2]]});
const {SpreadsheetFile} = await import(pathToFileURL(entry).href);
const {template, edits, estimate, preview, settings} = JSON.parse(readFileSync(0, 'utf8'));
const book = await SpreadsheetFile.importXlsx(new Uint8Array(Buffer.from(template, 'base64')));
for (const [tab, priceCell, price, refCell, ref] of edits) {
    const sheet = book.worksheets.getItem(tab);
    sheet.getRange(priceCell).values = [[price]];
    sheet.getRange(refCell).values = [[ref]];
}
const model = estimate && addCostSheets(book, estimate);
async function generate() {
    if (settings) {
        try {model.apply(settings);}
        catch (err) {
            if (!(err instanceof RangeError)) throw err;
            return 'invalid-settings';
        }
    }
    book.recalculate();
    if (preview) return JSON.stringify(model.snapshot());
    if (settings && !model.agrees(settings)) return 'estimate-mismatch';
    const out = await SpreadsheetFile.exportXlsx(book);
    return Buffer.from(out.data);
}
process.stdout.write(await generate());
