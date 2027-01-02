import { execFileSync } from "node:child_process";
import { readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { basename, join } from "node:path";

import { expect, test } from "@playwright/test";

import {
  BASELINE_DIR,
  GONE_ATTACHMENT,
  type GeometryRule,
  type SpecBaseline,
  assessScreen,
  readGeometry,
} from "./support/geometry";

interface ListedSuite {
  title: string;
  file: string;
  specs: { title: string; tests: { projectName: string }[] }[];
  suites?: ListedSuite[];
}

// UI-GEOM-1: the check is proven on small pages of its own — every rule goes red on a bad page and stays green on a
// good one. No application is loaded: the markup carries the class names the rules look at.

const BASE = `<style>
  body { margin: 0; padding: 16px; font: 14px/20px sans-serif; }
  button, input { box-sizing: border-box; height: 32px; margin: 0; border: 1px solid #888; background: #fff; }
  .row { display: flex; gap: 8px; align-items: center; margin-bottom: 16px; }
  .col { display: flex; flex-direction: column; gap: 8px; align-items: flex-start; }
</style>`;

interface Case {
  rule: GeometryRule;
  name: string;
  bad: string;
  good: string;
  width?: number;
}

const CASES: Case[] = [
  {
    rule: "chip-ellipsis",
    name: "a status cut by its own ellipsis, even with a hint",
    bad: `<span class="ant-tag" title="Returned for rework" style="display:inline-block;width:60px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis">Returned for rework</span>`,
    good: `<span class="ant-tag" style="display:inline-block;white-space:nowrap">Returned for rework</span>`,
  },
  {
    rule: "chip-ellipsis",
    name: "a row button with an ellipsis",
    bad: `<button class="ant-btn" title="Continue the draft" style="width:70px"><span style="display:block;overflow:hidden;white-space:nowrap;text-overflow:ellipsis">Continue the draft</span></button>`,
    good: `<button class="ant-btn">Continue the draft</button>`,
  },
  {
    rule: "chip-ellipsis",
    name: "a tag wider than its cell",
    bad: `<table style="table-layout:fixed;width:80px"><tbody><tr><td><span class="ant-tag" style="white-space:nowrap">Returned for rework</span></td></tr></tbody></table>`,
    good: `<table><tbody><tr><td><span class="ant-tag" style="white-space:nowrap">Returned for rework</span></td></tr></tbody></table>`,
  },
  {
    rule: "glued-text",
    name: "a note glued to the name",
    bad: `<div><span>Settlement<span style="font-size:12px">not all</span></span></div>`,
    good: `<div><span style="display:flex;gap:8px"><span>Settlement</span><span>not all</span></span></div>`,
  },
  {
    rule: "tall-cell",
    name: "a name in four lines",
    bad: `<table style="table-layout:fixed;width:70px"><thead><tr><th>Виза</th></tr></thead><tbody><tr><td>Константинопольский Александр Владиславович Второй</td></tr></tbody></table>`,
    good: `<table style="width:500px"><thead><tr><th>Виза</th></tr></thead><tbody><tr><td>Константинопольский А. В.</td></tr></tbody></table>`,
  },
  {
    rule: "hidden-columns",
    name: "a wide table whose box hides the rest",
    bad: `<div style="width:200px;overflow-x:hidden"><table style="width:600px"><tbody><tr><td>a</td><td>b</td></tr></tbody></table></div>`,
    good: `<div style="width:200px;overflow-x:auto"><table style="width:600px"><tbody><tr><td>a</td><td>b</td></tr></tbody></table></div>`,
  },
  {
    rule: "hidden-columns",
    name: "on a phone the name scrolls away",
    width: 390,
    bad: `<div style="width:300px;overflow-x:auto"><table style="width:600px"><tbody><tr><td>Name</td><td>Price</td></tr></tbody></table></div>`,
    good: `<div style="width:300px;overflow-x:auto"><table style="width:600px"><tbody><tr><td style="position:sticky;left:0">Name</td><td>Price</td></tr></tbody></table></div>`,
  },
  {
    rule: "tall-cell",
    name: "a name told to a screen reader to skip is still four lines to the eye",
    bad: `<table style="table-layout:fixed;width:130px"><thead><tr><th>Виза</th></tr></thead><tbody><tr><td><span aria-hidden="true">Константинопольский Александр Владиславович</span><br><span aria-hidden="true">Константинопольский Александр</span></td></tr></tbody></table>`,
    good: `<table style="table-layout:fixed;width:200px"><thead><tr><th>Виза</th></tr></thead><tbody><tr><td><span aria-hidden="true">Константинопольский А. В.</span></td></tr></tbody></table>`,
  },
  {
    rule: "word-break",
    name: "a name broken in the middle of a word",
    bad: `<div style="width:90px;overflow-wrap:break-word">Константинопольский</div>`,
    good: `<div style="width:300px;overflow-wrap:break-word">Константинопольский Александр, long.name@demo.example</div>`,
  },
  {
    rule: "chip-at-edge",
    name: "a status half behind the edge of its scrolling table",
    width: 1280,
    bad: `<div style="width:200px;overflow-x:auto"><table style="width:400px;table-layout:fixed"><tbody><tr><td style="width:150px">a</td><td><span class="ant-tag" style="white-space:nowrap">Returned for rework</span></td></tr></tbody></table></div>`,
    good: `<div style="width:400px;overflow-x:auto"><table style="width:400px;table-layout:fixed"><tbody><tr><td style="width:150px">a</td><td><span class="ant-tag" style="white-space:nowrap">Returned for rework</span></td></tr></tbody></table></div>`,
  },
  {
    rule: "control-on-table",
    name: "a button glued to the table above it",
    bad: `<table><tbody><tr><td>Row of the table</td></tr></tbody></table><button class="ant-btn">Add a line</button>`,
    good: `<table style="margin-bottom:8px"><tbody><tr><td>Row of the table</td></tr></tbody></table><button class="ant-btn">Add a line</button>`,
  },
  {
    rule: "cut-control",
    name: "the last segment behind the edge of its own scroll (the inbox filter on a phone)",
    width: 390,
    bad: `<div class="ant-segmented" style="width:300px;overflow-x:auto">
      <div style="display:flex;width:max-content">
        <div class="ant-segmented-item" style="padding:6px 12px;width:110px">Waiting</div>
        <div class="ant-segmented-item" style="padding:6px 12px;width:110px">Control</div>
        <div class="ant-segmented-item" style="padding:6px 12px;width:110px">All</div>
      </div></div>`,
    good: `<div class="ant-segmented" style="width:300px">
      <div style="display:flex;flex-wrap:wrap">
        <div class="ant-segmented-item" style="padding:6px 12px;width:110px">Waiting</div>
        <div class="ant-segmented-item" style="padding:6px 12px;width:110px">Control</div>
        <div class="ant-segmented-item" style="padding:6px 12px;width:110px">All</div>
      </div></div>`,
  },
  {
    rule: "cut-control",
    name: "a button past the edge of the viewport",
    width: 390,
    bad: `<div class="row" style="width:500px;justify-content:flex-end"><button>Register</button></div>`,
    good: `<div class="row"><button>Register</button></div>`,
  },
  {
    rule: "cut-control",
    name: "a button cut by a box that hides the rest",
    bad: `<div style="width:80px;overflow:hidden"><button style="width:120px">Register</button></div>`,
    good: `<div style="width:200px;overflow:hidden"><button style="width:120px">Register</button></div>`,
  },
  {
    rule: "cut-control",
    name: "a link in a table scrolls with the table, the same link beside it does not",
    bad: `<div style="width:120px;overflow-x:auto"><div style="width:400px;text-align:right"><a href="#">Open</a></div></div>`,
    good: `<div style="width:120px;overflow-x:auto"><table style="width:400px"><tbody><tr>
      <td style="text-align:right"><a href="#">Open</a></td></tr></tbody></table></div>`,
  },
  {
    rule: "cut-control",
    name: "a matrix announced as a table scrolls like one",
    bad: `<div style="width:120px;overflow-x:auto"><div style="width:400px;text-align:right"><button>Open</button></div></div>`,
    good: `<div style="width:120px;overflow-x:auto"><div role="table" style="width:400px;text-align:right"><button>Open</button></div></div>`,
  },
  {
    rule: "field-center",
    name: "the lens of the search above the centre",
    bad: `<div class="pf-gsearch" style="position:relative;width:300px">
      <span class="pf-gsearch-field" style="position:relative;display:flex">
        <span class="pf-gsearch-icon" style="position:absolute;left:8px;top:6px;height:16px;width:16px">q</span>
        <input class="pf-search" style="height:44px;width:100%" aria-label="Search">
      </span>
      <div class="pf-gsearch-pop" style="position:absolute;top:50px;left:0;width:100%">Found</div></div>`,
    good: `<div class="pf-gsearch" style="position:relative;width:300px">
      <span class="pf-gsearch-field" style="position:relative;display:flex">
        <span class="pf-gsearch-icon" style="position:absolute;left:8px;top:14px;height:16px;width:16px">q</span>
        <input class="pf-search" style="height:44px;width:100%" aria-label="Search">
      </span>
      <div class="pf-gsearch-pop" style="position:absolute;top:50px;left:0;width:100%">Found</div></div>`,
  },
  {
    rule: "pop-over-field",
    name: "the result list on the search field",
    bad: `<div class="pf-gsearch" style="position:relative;width:300px">
      <span class="pf-gsearch-field" style="position:relative;display:flex">
        <span class="pf-gsearch-icon" style="position:absolute;left:8px;top:14px;height:16px;width:16px">q</span>
        <input class="pf-search" style="height:44px;width:100%" aria-label="Search">
      </span>
      <div class="pf-gsearch-pop" style="position:absolute;top:38px;left:0;width:100%">Found</div></div>`,
    good: `<div class="pf-gsearch" style="position:relative;width:300px">
      <span class="pf-gsearch-field" style="position:relative;display:flex">
        <span class="pf-gsearch-icon" style="position:absolute;left:8px;top:14px;height:16px;width:16px">q</span>
        <input class="pf-search" style="height:44px;width:100%" aria-label="Search">
      </span>
      <div class="pf-gsearch-pop" style="position:absolute;top:50px;left:0;width:100%">Found</div></div>`,
  },
  {
    rule: "field-center",
    name: "a number stuck to the top of its frame",
    bad: `<div class="ant-input-number" style="display:inline-block;height:44px;border:1px solid #888">
      <input class="ant-input-number-input" style="display:block;height:30px;border:0" aria-label="Days" value="5"></div>`,
    good: `<div class="ant-input-number" style="display:inline-block;height:44px;border:1px solid #888">
      <input class="ant-input-number-input" style="display:block;height:42px;border:0" aria-label="Days" value="5"></div>`,
  },
  {
    rule: "buttons-stuck",
    name: "side by side",
    bad: `<div class="row" style="gap:2px"><button>Save</button><button>Cancel</button></div>`,
    good: `<div class="row"><button>Save</button><button>Cancel</button></div>`,
  },
  {
    rule: "buttons-stuck",
    name: "stacked",
    bad: `<div class="col" style="gap:0"><button>Save</button><button>Save</button></div>`,
    good: `<div class="col"><button>Save</button><button>Save</button></div>`,
  },
  {
    rule: "buttons-stuck",
    name: "a named group is left alone",
    bad: `<div class="row" style="gap:0"><button>Day</button><button>Week</button></div>`,
    good: `<div class="row ant-segmented" style="gap:0"><button>Day</button><button>Week</button></div>`,
  },
  {
    rule: "buttons-stuck",
    name: "one over the other by two pixels",
    bad: `<div class="row" style="gap:0"><button>Save</button><button style="margin-left:-2px">Cancel</button></div>`,
    good: `<div class="row"><button>Save</button><button>Cancel</button></div>`,
  },
  {
    rule: "buttons-stuck",
    name: "stacked over each other by three pixels",
    bad: `<div class="col" style="gap:0"><button>Save</button><button style="margin-top:-3px">Back</button></div>`,
    good: `<div class="col"><button>Save</button><button>Back</button></div>`,
  },
  {
    rule: "buttons-stuck",
    name: "wrapped two-line buttons",
    bad: `<div class="row" style="gap:2px"><button style="height:54px;width:80px">Send the document</button><button style="height:54px">Back</button></div>`,
    good: `<div class="row"><button style="height:54px;width:80px">Send the document</button><button style="height:54px">Back</button></div>`,
  },
  {
    rule: "row-height",
    name: "a wrapped button beside a field",
    bad: `<div class="row"><input class="ant-input" placeholder="Name"><button style="height:54px;width:80px">Find the company</button></div>`,
    good: `<div class="row"><input class="ant-input" placeholder="Name"><button style="width:160px">Find the company</button></div>`,
  },
  {
    rule: "row-height",
    name: "field and button",
    bad: `<div class="row"><input class="ant-input" placeholder="Name"><button style="height:24px">Find</button></div>`,
    good: `<div class="row"><input class="ant-input" placeholder="Name"><button>Find</button></div>`,
  },
  {
    rule: "button-widths",
    name: "stacked",
    bad: `<div class="col"><button style="width:120px">Send</button><button style="width:90px">Back</button></div>`,
    good: `<div class="col"><button style="width:120px">Send</button><button style="width:120px">Back</button></div>`,
  },
  {
    rule: "button-widths",
    name: "a wide button over a row of two is a grid",
    bad: `<div class="col"><button style="width:200px">Approve</button><button style="width:90px">Back</button></div>`,
    good: `<div class="col" style="width:200px"><button style="width:200px">Approve</button>
      <div class="row"><button style="width:96px">Back</button><button style="width:96px">Reject</button></div></div>`,
  },
  {
    rule: "button-widths",
    name: "full width on a wide screen",
    bad: `<div style="width:600px"><button class="ant-btn ant-btn-block" style="width:100%">Send</button></div>`,
    good: `<div style="width:300px"><button class="ant-btn ant-btn-block" style="width:100%">Send</button></div>`,
    width: 1280,
  },
  {
    rule: "button-widths",
    name: "the single action of a narrow centred form is an exception",
    bad: `<form style="width:350px"><button class="ant-btn ant-btn-block" style="width:100%">Sign in</button></form>`,
    good: `<form style="width:350px;margin:0 auto"><button class="ant-btn ant-btn-block" style="width:100%">Sign in</button></form>`,
    width: 1280,
  },
  {
    rule: "button-widths",
    name: "16 px apart is one stack, 24 px is two blocks",
    bad: `<div class="col" style="gap:16px"><button style="width:120px">Send</button><button style="width:90px">Back</button></div>`,
    good: `<div class="col" style="gap:24px"><button style="width:120px">Send</button><button style="width:90px">Back</button></div>`,
  },
  {
    rule: "button-widths",
    name: "a line between them makes two blocks",
    bad: `<div class="col" style="gap:8px"><button style="width:120px">Send</button><button style="width:90px">Back</button></div>`,
    good: `<div class="col" style="gap:8px"><button style="width:120px">Send</button><hr style="align-self:stretch;margin:0;border:0;border-top:1px solid #888"><button style="width:90px">Back</button></div>`,
  },
  {
    rule: "button-widths",
    name: "the border of the next block is a line too",
    bad: `<div class="col"><button style="width:120px">Send</button><div style="padding-top:8px"><button style="width:90px">Back</button></div></div>`,
    good: `<div class="col"><button style="width:120px">Send</button><div style="align-self:stretch;padding-top:8px;border-top:1px solid #888"><button style="width:90px">Back</button></div></div>`,
  },
  {
    rule: "button-widths",
    name: "a column as wide as its longest label",
    bad: `<div class="col" style="width:600px;align-items:stretch"><button class="ant-btn" style="padding:0 15px">Mark that the payment order has been asked for from the client</button>
      <button class="ant-btn" style="padding:0 15px">Copy</button></div>`,
    good: `<div class="col" style="width:max-content;align-items:stretch"><button class="ant-btn" style="padding:0 15px">Mark that the payment order has been asked for from the client</button>
      <button class="ant-btn" style="padding:0 15px">Copy</button></div>`,
    width: 1280,
  },
  {
    rule: "button-widths",
    name: "a button on its own across the panel",
    bad: `<div style="width:600px"><button class="ant-btn" style="width:100%">Copy the text</button></div>`,
    good: `<div style="width:600px"><button class="ant-btn" style="padding:0 15px">Copy the text</button></div>`,
    width: 1280,
  },
  {
    rule: "button-widths",
    name: "a column of long labels of different widths",
    bad: `<div class="col"><button class="ant-btn" style="padding:0 15px">Mark that the payment order has been asked for from the client</button>
      <button class="ant-btn" style="padding:0 15px">Copy</button></div>`,
    good: `<div class="col" style="width:max-content;align-items:stretch"><button class="ant-btn" style="padding:0 15px">Mark that the payment order has been asked for from the client</button>
      <button class="ant-btn" style="padding:0 15px">Copy</button></div>`,
    width: 1280,
  },
  {
    rule: "cut-text",
    name: "no ellipsis",
    bad: `<div style="width:80px;overflow:hidden;white-space:nowrap">A rather long company name</div>`,
    good: `<div style="width:80px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis">A rather long company name</div>`,
  },
  {
    rule: "cut-text",
    name: "a table cut by its container",
    bad: `<div style="width:120px;overflow:hidden"><table style="width:400px"><tr><td style="width:200px">One</td><td>Two</td></tr></table></div>`,
    good: `<div style="width:120px;overflow:auto"><table style="width:400px"><tr><td style="width:200px">One</td><td>Two</td></tr></table></div>`,
  },
  {
    rule: "cut-text",
    name: "a hint instead of an ellipsis",
    bad: `<div style="width:80px;overflow:hidden;white-space:nowrap">A rather long company name</div>`,
    good: `<div title="A rather long company name" style="width:80px;overflow:hidden;white-space:nowrap">A rather long company name</div>`,
  },
  {
    rule: "overlap",
    name: "text on a button",
    bad: `<button style="width:120px">Send</button><div style="margin-top:-26px">Waiting for the answer</div>`,
    good: `<button style="width:120px">Send</button><div style="margin-top:8px">Waiting for the answer</div>`,
  },
  {
    rule: "cut-text",
    name: "a skip link parked above the page is not cut",
    bad: `<a style="position:absolute;left:8px;top:8px;width:40px;overflow:hidden;white-space:nowrap">Skip to the content</a>`,
    good: `<a style="position:absolute;left:8px;top:-48px;width:40px;overflow:hidden;white-space:nowrap">Skip to the content</a>`,
  },
  {
    rule: "overlap",
    name: "the folded body of details is not painted",
    bad: `<details open style="height:20px"><summary>More</summary>Server log line</details><div>Name</div>`,
    good: `<details><summary>More</summary>Server log line</details><div>Name</div>`,
  },
  {
    rule: "left-edge",
    name: "blocks held by the right edge",
    bad: `<form style="width:300px"><div style="width:200px">One</div><div style="width:200px;margin-left:4px">Two</div></form>`,
    good: `<form style="width:300px"><div style="width:200px;margin-left:96px">Name</div><div style="width:196px;margin-left:100px">Hello</div></form>`,
  },
  {
    rule: "overlap",
    name: "a drop-down of its own lies over the page",
    bad: `<div style="height:0"><div style="position:relative">Found clients</div></div><div>Name of the page</div>`,
    good: `<div style="height:0"><div style="position:absolute;z-index:10;background:#fff">Found clients</div></div><div>Name of the page</div>`,
  },
  {
    rule: "button-widths",
    name: "a mark under a button is not a stack",
    bad: `<div class="col"><button style="width:200px">Add a remark</button><button style="width:90px">Remove</button></div>`,
    good: `<div class="col"><button style="width:200px">Add a remark</button><button style="width:40px">×</button></div>`,
  },
  {
    rule: "page-overflow",
    name: "sideways",
    bad: `<div style="width:3000px;height:10px"></div>`,
    good: `<div style="width:100%;height:10px"></div>`,
  },
  {
    rule: "page-overflow",
    name: "the inner scroll container of the shell",
    bad: `<main style="overflow:auto;height:200px"><div style="width:3000px;height:10px"></div></main>`,
    good: `<main style="overflow:auto;height:200px"><div class="ant-table-content" style="overflow:auto">
      <div style="width:3000px;height:10px"></div></div></main>`,
  },
  {
    rule: "page-overflow",
    name: "the body of an open window",
    bad: `<div role="dialog" aria-modal="true" style="width:300px;height:200px"><div class="ant-modal-body" style="overflow:auto">
      <div style="width:900px;height:10px"></div></div></div>`,
    good: `<div role="dialog" aria-modal="true" style="width:300px;height:200px"><div class="ant-modal-body" style="overflow:auto">
      <div style="width:200px;height:10px"></div></div></div>`,
  },
  {
    rule: "page-overflow",
    name: "the document with a window open",
    bad: `<div style="width:3000px;height:10px"></div><div role="dialog" aria-modal="true" style="width:300px;height:100px">Note</div>`,
    good: `<div role="dialog" aria-modal="true" style="width:300px;height:100px">Note</div>`,
  },
  {
    rule: "left-edge",
    name: "drift in a column",
    bad: `<form><div>Company</div><div style="margin-left:4px">Contact</div></form>`,
    good: `<form><div>Company</div><div style="margin-left:24px">Contact, indented on purpose</div></form>`,
  },
  {
    rule: "note-gap",
    name: "a hint under a button",
    bad: `<div><button>Send a probe</button><div class="pf-hint">The bot sends a message</div></div>`,
    good: `<div><button>Send a probe</button><div class="pf-hint" style="margin-top:8px">The bot sends a message</div></div>`,
  },
  {
    rule: "note-gap",
    name: "a label on its field",
    bad: `<div><label for="a" style="display:block">From</label><input id="a" class="ant-input"></div>`,
    good: `<div><label for="a" style="display:block;margin-bottom:4px">From</label><input id="a" class="ant-input"></div>`,
  },
  {
    rule: "note-gap",
    name: "a label around its own box is the control",
    bad: `<div><span class="pf-hint" style="display:block">Who</span><input class="ant-input"></div>`,
    good: `<div><label style="display:block"><input type="checkbox">Agree</label><button>Save</button></div>`,
  },
  {
    rule: "note-gap",
    name: "a hint beside a button",
    bad: `<div class="row" style="gap:1px"><button>Copy</button><span class="pf-hint">Shown once</span></div>`,
    good: `<div class="row"><button>Copy</button><span class="pf-hint">Shown once</span></div>
      <div style="display:flex"><div class="pf-hint" style="flex:1">Short</div><button>Open</button></div>`,
  },
  {
    rule: "card-edge",
    name: "the title and the body of a card",
    bad: `<div class="pf-card" style="width:300px"><div class="pf-card-head" style="padding:12px 24px"><h2>Deputy</h2></div><p style="padding:0 16px">Nobody yet</p></div>`,
    good: `<div class="pf-card" style="width:300px"><div class="pf-card-head" style="padding:12px 16px"><h2>Deputy</h2></div><p style="padding:0 16px">Nobody yet</p></div>`,
  },
  {
    rule: "card-edge",
    name: "a band across the card and a centred empty state are not an edge",
    bad: `<div class="pf-card" style="width:300px"><div class="pf-card-head" style="padding:12px 24px"><h2>Documents</h2></div><button style="margin-left:16px">Add</button></div>`,
    good: `<div class="pf-card" style="width:300px"><div class="pf-card-head" style="padding:12px 24px"><h2>Documents</h2></div>
      <div style="background:#eef;padding:8px 24px">Focused row</div><p style="padding-left:100px">Empty</p>
      <p style="text-align:center;margin:0 4px">A centred line of an empty state, nearly as wide as the card</p></div>`,
  },
  {
    rule: "stretched-control",
    name: "a text field across a wide screen",
    bad: `<div style="width:900px"><label>Carrier<input class="ant-input" style="width:100%"></label></div>`,
    good: `<div style="width:900px"><label>Carrier<input class="ant-input" style="width:480px"></label></div>`,
    width: 1280,
  },
  {
    rule: "stretched-control",
    name: "a long one-line field has a wider limit",
    bad: `<div class="pf-w-long"><input class="ant-input" style="width:700px" aria-label="Subject"></div>`,
    good: `<div class="pf-w-long"><input class="ant-input" style="width:640px" aria-label="Subject"></div>`,
    width: 1280,
  },
  {
    rule: "stretched-control",
    name: "a number and a date are short",
    bad: `<div class="ant-picker" style="width:300px"><input aria-label="Date"></div>`,
    good: `<div class="ant-picker" style="width:240px"><input aria-label="Date" style="width:200px"></div>`,
    width: 1280,
  },
  {
    rule: "stretched-control",
    name: "a button is as wide as its words",
    bad: `<div style="width:900px"><button class="ant-btn" style="width:340px">Save</button></div>`,
    good: `<div style="width:900px"><button class="ant-btn" style="width:320px">Save</button></div>`,
    width: 1280,
  },
  {
    rule: "stretched-control",
    name: "a side panel fills with its controls, a wider one does not",
    bad: `<div class="ant-drawer-content-wrapper" style="width:900px"><input class="ant-input" style="width:100%" aria-label="Name"></div>`,
    good: `<div class="ant-drawer-content-wrapper" style="width:640px"><input class="ant-input" style="width:100%" aria-label="Name"></div>`,
    width: 1280,
  },
  {
    rule: "stretched-control",
    name: "multi-line text, a table cell and the header search are exceptions",
    bad: `<div><input class="ant-input" type="search" style="width:900px" aria-label="Search"></div>`,
    good: `<div class="pf-gsearch"><input class="ant-input" type="search" style="width:900px" aria-label="Search"></div>
      <textarea class="ant-input" style="width:900px" aria-label="Note"></textarea>
      <table><tbody><tr><td><input class="ant-input" style="width:900px" aria-label="Price"></td></tr></tbody></table>`,
    width: 1280,
  },
  {
    rule: "stretched-control",
    name: "a header of a card is not the application header",
    bad: `<header><input class="ant-input" style="width:900px" aria-label="Title"></header>`,
    good: `<header><input class="ant-input" style="width:480px" aria-label="Title"></header>`,
    width: 1280,
  },
  {
    rule: "stretched-control",
    name: "long words make a long button, and its column follows it",
    bad: `<form style="width:400px"><button class="ant-btn" style="width:360px">Save</button><button class="ant-btn">Cancel</button></form>`,
    good: `<div style="display:flex;flex-direction:column;align-items:stretch;width:max-content">
      <button class="ant-btn">Mark that the payment order for this invoice has been requested from the client</button>
      <button class="ant-btn">Send</button></div>`,
    width: 1280,
  },
  {
    rule: "detached-field",
    name: "a value field at the far edge of its line",
    bad: `<ul style="width:900px"><li style="display:grid;grid-template-columns:1fr 128px;gap:8px"><div>Flange</div><input class="ant-input" aria-label="Ship"></li></ul>`,
    good: `<ul style="width:900px"><li style="display:grid;grid-template-columns:fit-content(480px) 128px;gap:8px"><div>Flange</div><input class="ant-input" aria-label="Ship"></li></ul>`,
    width: 1280,
  },
  {
    rule: "detached-field",
    name: "a narrowed control left in a wide track",
    bad: `<div style="display:grid;grid-template-columns:1fr 110px;gap:8px;width:900px"><input class="ant-input" style="max-width:480px" aria-label="Product"><input class="ant-input" aria-label="Quantity"></div>`,
    good: `<div style="display:grid;grid-template-columns:minmax(0,480px) 110px;gap:8px;width:900px"><input class="ant-input" aria-label="Product"><input class="ant-input" aria-label="Quantity"></div>`,
    width: 1280,
  },
  {
    rule: "stretched-control",
    name: "a text button whose click area runs far past its words",
    bad: `<div style="display:grid;grid-template-columns:480px auto;width:900px"><span>Line</span><button class="ant-btn ant-btn-text" style="border:0;background:transparent">×</button></div>`,
    good: `<div style="display:grid;grid-template-columns:480px auto;justify-content:start;width:900px"><span>Line</span><button class="ant-btn ant-btn-text" style="border:0;background:transparent">×</button></div>`,
    width: 1280,
  },
  {
    rule: "detached-field",
    name: "equal label and field columns do not excuse the gap",
    bad: `<div style="display:grid;grid-template-columns:1fr 1fr;width:1200px"><span>Name</span><input class="ant-input" aria-label="Name"></div>`,
    good: `<div style="display:grid;grid-template-columns:200px 400px;gap:8px;width:1200px"><span style="justify-self:end">Name</span><input class="ant-input" aria-label="Name"></div>`,
    width: 1280,
  },
  {
    rule: "detached-field",
    name: "a name set as a heading in a list row is not a card header",
    bad: `<ul style="width:900px"><li style="display:flex;justify-content:space-between"><h4 style="margin:0">Nut</h4><input class="ant-input" style="width:120px" aria-label="Ship"></li></ul>`,
    good: `<ul style="width:900px"><li style="display:flex;gap:8px"><h4 style="margin:0">Nut</h4><input class="ant-input" style="width:120px" aria-label="Ship"></li></ul>`,
    width: 1280,
  },
  {
    rule: "detached-field",
    name: "equal columns, a column filled by another line, cards, a toolbar and a titled header are exceptions",
    bad: `<div style="display:flex;width:900px"><span style="width:700px">Flange</span><input class="ant-input" style="width:120px" aria-label="Ship"></div>`,
    good: `<div style="display:grid;grid-template-columns:1fr 1fr;width:900px"><input class="ant-input" style="width:120px" aria-label="Date"><input class="ant-input" aria-label="Name"></div>
      <ul style="width:900px"><li style="display:grid;grid-template-columns:400px 128px;gap:8px"><div>Nut</div><input class="ant-input" aria-label="Ship"></li>
      <li style="display:grid;grid-template-columns:400px 128px;gap:8px"><div style="background:#eee"><input class="ant-input" style="width:400px" aria-label="Name"></div><input class="ant-input" aria-label="Ship"></li></ul>
      <div class="pf-filter-bar" style="display:flex;justify-content:space-between;width:900px"><span style="width:100px">All</span><input class="ant-input" style="width:120px" aria-label="Sort"></div>
      <div style="display:flex;justify-content:space-between;width:900px"><h2 style="margin:0;font-size:14px">Card title</h2><input class="ant-input" style="width:120px" aria-label="Recipient"></div>
      <div style="display:grid;grid-template-columns:170px 120px;gap:8px;width:900px"><div>Centrifugal pumping unit assembly</div><input class="ant-input" aria-label="Count"></div>
      <div style="display:flex;gap:16px;width:900px"><div class="ant-card" style="width:700px">Facts</div><input class="ant-input" style="width:120px" aria-label="Note"></div>`,
    width: 1280,
  },
];

test.describe("UI-GEOM-1 · geometry rules", () => {
  for (const item of CASES) {
    test(`${item.rule}: ${item.name}`, async ({ page }) => {
      await page.setViewportSize({ width: item.width ?? 1024, height: 700 });
      const rulesOn = async (body: string): Promise<GeometryRule[]> => {
        await page.setContent(`<!doctype html>${BASE}${body}`);
        return (await readGeometry(page)).violations.map((v) => v.rule);
      };
      expect(await rulesOn(item.bad)).toContain(item.rule);
      expect(await rulesOn(item.good)).not.toContain(item.rule);
    });
  }

  test("stretched-control: below 1280 a full-width field and button are right", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1024, height: 700 });
    await page.setContent(`<!doctype html>${BASE}<input class="ant-input" style="width:900px" aria-label="Name">
      <button class="ant-btn" style="width:900px">Save</button>`);
    const rules = (await readGeometry(page)).violations.map((v) => v.rule);
    expect(rules).not.toContain("stretched-control");
  });

  test("an element without a name keeps its key through a class rename", async ({ page }) => {
    const elements = async (cell: string): Promise<string[]> => {
      await page.setContent(`<!doctype html>${BASE}<table><thead><tr><th>Margin</th><th>Visa</th></tr></thead>
        <tbody><tr><td style="display:flex;gap:8px"><span class="${cell}"><input class="ant-input"></span>
        <button style="height:24px">Confirm</button></td><td></td></tr></tbody></table>`);
      return (await readGeometry(page)).violations.map((v) => v.element);
    };
    const before = await elements("pf-col-num");
    expect(before).toEqual(["button «Confirm» + field in column «Margin»"]);
    expect(await elements("pf-calc-margin")).toEqual(before);
  });

  test("a screen that never settles only warns about a new violation", async ({ page }) => {
    const stuck = `<div class="row" style="gap:0"><button>Probe one</button><button>Probe two</button></div>`;
    await page.setContent(`<!doctype html>${BASE}${stuck}`);
    const still = await assessScreen(page);
    expect(still.fresh).toHaveLength(1);
    expect(still.unsure).toEqual([]);
    await page.setContent(
      `<!doctype html>${BASE}${stuck}<div class="ant-spin-spinning">Loading</div>`,
    );
    const spinning = await assessScreen(page);
    expect(spinning.fresh).toEqual([]);
    expect(spinning.unsure).toHaveLength(1);
  });

  test("an open dialog is the screen, the page under it is not read", async ({ page }) => {
    await page.setContent(`<!doctype html>${BASE}
      <div class="row" style="gap:0"><button>Under</button><button>Mask</button></div>
      <div role="dialog" aria-modal="true" style="position:fixed;inset:100px;background:#fff">
        <h2>Order 15</h2><div class="row"><button>Save</button><button>Cancel</button></div>
      </div>`);
    const geometry = await readGeometry(page);
    expect(geometry.screen).toContain("[Order #]");
    expect(geometry.violations).toEqual([]);
  });
});

test.describe("UI-GEOM-1 · geometry rules under a finger", () => {
  test.use({ hasTouch: true, isMobile: true });

  test("touch-height: a control lower than the touch norm", async ({ page }) => {
    const heights = async (height: number): Promise<GeometryRule[]> => {
      await page.setContent(`<!doctype html>${BASE}<div class="row">
        <input class="ant-input" style="height:${String(height)}px" aria-label="Name">
        <button role="radio" style="height:16px">o</button></div>`);
      return (await readGeometry(page)).violations.map((v) => v.rule);
    };
    expect(await heights(32)).toContain("touch-height");
    expect(await heights(44)).not.toContain("touch-height");
  });
});

/** `spec › project › titles` of every test there is, whatever shard runs it (`--list` starts no server). */
function allTests(): Set<string> {
  const out = execFileSync("pnpm", ["exec", "playwright", "test", "--list", "--reporter=json"], {
    cwd: join(BASELINE_DIR, "..", ".."),
    encoding: "utf8",
    maxBuffer: 64 * 1024 * 1024,
  });
  const names = new Set<string>();
  const walk = (suite: ListedSuite, titles: string[]): void => {
    const spec = basename(suite.file).replace(/\.spec\.ts$/, "");
    for (const item of suite.specs) {
      for (const { projectName } of item.tests) {
        names.add(`${spec} › ${projectName} › ${[...titles, item.title].join(" › ")}`);
      }
    }
    for (const child of suite.suites ?? []) walk(child, [...titles, child.title]);
  };
  // the outermost suite of each file is the file itself, not part of the title
  for (const file of (JSON.parse(out) as { suites: ListedSuite[] }).suites) walk(file, []);
  return names;
}

// A warning like any stale entry; the update run removes such entries.
test("UI-GEOM-1 · entries of tests that are gone", async ({ isMobile }) => {
  test.skip(isMobile, "one look at the files is enough");
  const names = allTests();
  const update = Boolean(process.env["GEOMETRY_UPDATE"]);
  const gone: string[] = [];
  for (const file of readdirSync(BASELINE_DIR)) {
    const spec = basename(file, ".json");
    const path = join(BASELINE_DIR, file);
    const listed = JSON.parse(readFileSync(path, "utf8")) as SpecBaseline;
    const kept = Object.entries(listed).filter(([name]) => names.has(`${spec} › ${name}`));
    if (kept.length === Object.keys(listed).length) continue;
    gone.push(
      ...Object.keys(listed)
        .map((name) => `${spec} › ${name}`)
        .filter((name) => !names.has(name)),
    );
    if (!update) continue;
    if (kept.length === 0) rmSync(path);
    else writeFileSync(path, `${JSON.stringify(Object.fromEntries(kept), null, 2)}\n`);
  }
  // the reporter prints the warning
  if (gone.length > 0 && !update) {
    await test.info().attach(GONE_ATTACHMENT, {
      body: JSON.stringify(gone),
      contentType: "application/json",
    });
  }
});
