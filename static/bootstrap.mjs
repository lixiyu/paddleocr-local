import './vendor/pdfjs/iterator-polyfill.mjs';
import * as pdfjsLib from './vendor/pdfjs/pdf.min.mjs';

pdfjsLib.GlobalWorkerOptions.workerSrc = '/static/vendor/pdfjs/pdf.worker.bootstrap.mjs';
globalThis.pdfjsLib = pdfjsLib;

await import('./app.js?v=109');
