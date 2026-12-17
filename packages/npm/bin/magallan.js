#!/usr/bin/env node
"use strict";

const { runCliWrapper } = require("../lib/launcher");

runCliWrapper(process.argv.slice(2)).then((exitCode) => {
  process.exitCode = exitCode;
});
