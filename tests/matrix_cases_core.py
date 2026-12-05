"""Core grammar profile matrix fixtures (indent_block through go_package)."""

from codepack.domain.contracts import EdgeKind
from tests.matrix_models import LanguageMatrixCase

CORE_MATRIX_CASES: dict[str, LanguageMatrixCase] = {
    # Grammar family profile: indent_block.
    "python": LanguageMatrixCase(
        "import os\nclass App:\n    def run(self):\n        return helper()\n",
        ("App", "App.run"),
        True,
        ((EdgeKind.IMPORTS, "os"), (EdgeKind.CALLS, "helper")),
    ),
    "cython": LanguageMatrixCase(
        (
            "cimport cython\n"
            "cdef class Point:\n"
            "    cdef int x\n"
            "cpdef int add(int a, int b):\n"
            "    return a + b\n"
        ),
        ("Point", "add"),
        True,
        ((EdgeKind.IMPORTS, "cython"),),
    ),
    "starlark": LanguageMatrixCase(
        'load("//defs.bzl", "rule_fn")\ndef build(ctx):\n    return helper(ctx)\n',
        ("build",),
        True,
        ((EdgeKind.IMPORTS, "//defs.bzl"), (EdgeKind.CALLS, "helper")),
    ),
    "nim": LanguageMatrixCase(
        (
            "import strutils\n"
            "type Point = object\n"
            "  x: int\n"
            "proc add(a, b: int): int =\n"
            "  result = a + b\n"
        ),
        ("Point", "add"),
        True,
        ((EdgeKind.IMPORTS, "strutils"),),
    ),
    "gdscript": LanguageMatrixCase(
        "extends Node\nclass_name Player\nfunc ready():\n\thelper(1)\n",
        ("Player", "ready"),
        True,
        ((EdgeKind.CALLS, "helper"),),
    ),
    # Grammar family profile: es_module.
    "javascript": LanguageMatrixCase(
        "import { ok } from './m';\nexport class App { run() { return ok(); } }\n",
        ("App", "App.run"),
        True,
        ((EdgeKind.IMPORTS, "./m"), (EdgeKind.EXPORTS, "App"), (EdgeKind.CALLS, "ok")),
    ),
    "jsx": LanguageMatrixCase(
        "import React from 'react';\nexport function App() { helper(); return <div />; }\n",
        ("App",),
        True,
        ((EdgeKind.IMPORTS, "react"), (EdgeKind.EXPORTS, "App"), (EdgeKind.CALLS, "helper")),
    ),
    "typescript": LanguageMatrixCase(
        (
            "import { Foo } from './foo';\n"
            "interface IRun { run(): void; }\n"
            "export class App implements IRun { run(): void { helper(); } }\n"
        ),
        ("IRun", "App", "App.run"),
        True,
        (
            (EdgeKind.IMPORTS, "./foo"),
            (EdgeKind.EXPORTS, "App"),
            (EdgeKind.IMPLEMENTS, "IRun"),
            (EdgeKind.CALLS, "helper"),
        ),
    ),
    "tsx": LanguageMatrixCase(
        (
            "import React from 'react';\n"
            "export function App(): JSX.Element { helper(); return <div />; }\n"
        ),
        ("App",),
        True,
        ((EdgeKind.IMPORTS, "react"), (EdgeKind.EXPORTS, "App"), (EdgeKind.CALLS, "helper")),
    ),
    "actionscript": LanguageMatrixCase(
        (
            "package app {\n"
            "  import flash.display.Sprite;\n"
            "  public class App extends Sprite {\n"
            "    public function run(): void { helper(); }\n"
            "  }\n"
            "}\n"
        ),
        ("app", "app.App", "app.App.run"),
        True,
        ((EdgeKind.IMPORTS, "flash.display.Sprite"), (EdgeKind.CALLS, "helper")),
    ),
    # Grammar family profile: c_preproc.
    "c": LanguageMatrixCase(
        '#include "app.h"\nstruct Point { int x; };\nint add(int a, int b) { return helper(a); }\n',
        ("Point", "add"),
        True,
        ((EdgeKind.IMPORTS, "app.h"), (EdgeKind.CALLS, "helper")),
    ),
    "cpp": LanguageMatrixCase(
        (
            "#include <vector>\n"
            "class Base {};\n"
            "class App : public Base {\n"
            "public:\n"
            "  int run() { return helper(); }\n"
            "};\n"
        ),
        ("Base", "App", "App.run"),
        True,
        ((EdgeKind.IMPORTS, "vector"), (EdgeKind.INHERITS, "Base"), (EdgeKind.CALLS, "helper")),
    ),
    "objc": LanguageMatrixCase(
        (
            "#import <Foundation/Foundation.h>\n"
            "@interface App : NSObject\n"
            "- (void)run;\n"
            "@end\n"
            "@implementation App\n"
            "- (void)run { helper(); }\n"
            "@end\n"
        ),
        ("App", "App.run"),
        True,
        ((EdgeKind.IMPORTS, "Foundation/Foundation.h"), (EdgeKind.CALLS, "helper")),
    ),
    "cuda": LanguageMatrixCase(
        "#include <cuda_runtime.h>\n__global__ void kernel(int *a) { helper(a); }\n",
        ("kernel",),
        True,
        ((EdgeKind.IMPORTS, "cuda_runtime.h"), (EdgeKind.CALLS, "helper")),
    ),
    "arduino": LanguageMatrixCase(
        "#include <Arduino.h>\nvoid setup() { pinMode(13, OUTPUT); }\nvoid loop() {}\n",
        ("setup", "loop"),
        True,
        ((EdgeKind.IMPORTS, "Arduino.h"), (EdgeKind.CALLS, "pinMode")),
    ),
    "d": LanguageMatrixCase(
        (
            "import std.stdio;\n"
            "class Base {}\n"
            "class App : Base {\n"
            "  int run() { return helper(); }\n"
            "}\n"
        ),
        ("Base", "App", "App.run"),
        True,
        ((EdgeKind.IMPORTS, "std.stdio"), (EdgeKind.INHERITS, "Base"), (EdgeKind.CALLS, "helper")),
    ),
    "glsl": LanguageMatrixCase(
        (
            '#include "common.glsl"\n'
            "struct Light { vec3 pos; };\n"
            "float add(float a, float b) { return helper(a); }\n"
        ),
        ("Light", "add"),
        True,
        ((EdgeKind.IMPORTS, "common.glsl"), (EdgeKind.CALLS, "helper")),
    ),
    "hlsl": LanguageMatrixCase(
        (
            '#include "common.hlsl"\n'
            "struct Light { float3 pos; };\n"
            "float add(float a, float b) { return helper(a); }\n"
        ),
        ("Light", "add"),
        True,
        ((EdgeKind.IMPORTS, "common.hlsl"), (EdgeKind.CALLS, "helper")),
    ),
    # Grammar family profile: class_oop.
    "java": LanguageMatrixCase(
        (
            "package com.acme.app;\n"
            "import java.util.List;\n"
            "class Base {}\n"
            "class App extends Base { void run() { helper(); } }\n"
        ),
        ("Base", "App", "App.run"),
        True,
        (
            (EdgeKind.IMPORTS, "java.util.List"),
            (EdgeKind.INHERITS, "Base"),
            (EdgeKind.CALLS, "helper"),
        ),
        forbidden_edges=((EdgeKind.IMPORTS, "com.acme.app"),),
    ),
    "kotlin": LanguageMatrixCase(
        (
            "import kotlin.collections.List\n"
            "open class Base\n"
            "class App : Base() { fun run() { helper() } }\n"
        ),
        ("Base", "App", "App.run"),
        True,
        (
            (EdgeKind.IMPORTS, "kotlin.collections.List"),
            (EdgeKind.INHERITS, "Base"),
            (EdgeKind.CALLS, "helper"),
        ),
    ),
    "scala": LanguageMatrixCase(
        (
            "import scala.collection.Seq\n"
            "class Base\n"
            "class App extends Base { def run(): Unit = { helper() } }\n"
        ),
        ("Base", "App", "App.run"),
        True,
        ((EdgeKind.INHERITS, "Base"), (EdgeKind.CALLS, "helper")),
    ),
    "csharp": LanguageMatrixCase(
        "using System;\nclass Base {}\nclass App : Base { void Run() { Helper(); } }\n",
        ("Base", "App", "App.Run"),
        True,
        ((EdgeKind.IMPORTS, "System"), (EdgeKind.INHERITS, "Base"), (EdgeKind.CALLS, "Helper")),
    ),
    "groovy": LanguageMatrixCase(
        "def run() { helper() }\n",
        ("run",),
        False,
    ),
    "dart": LanguageMatrixCase(
        (
            "import 'dart:math';\n"
            "class Base {}\n"
            "class App extends Base implements IRun { void run() { helper(); } }\n"
        ),
        ("Base", "App", "App.run"),
        True,
        (
            (EdgeKind.IMPORTS, "dart:math"),
            (EdgeKind.INHERITS, "Base"),
            (EdgeKind.IMPLEMENTS, "IRun"),
        ),
        forbidden_symbols=("App.run.run",),
    ),
    "haxe": LanguageMatrixCase(
        (
            "import haxe.ds.StringMap;\n"
            "class Base {}\n"
            "class App extends Base { public function run():Void { helper(); } }\n"
        ),
        ("Base", "App", "App.run"),
        True,
        ((EdgeKind.IMPORTS, "haxe.ds.StringMap"), (EdgeKind.CALLS, "helper")),
    ),
    "hack": LanguageMatrixCase(
        (
            "<?hh\n"
            "use Foo\\Bar;\n"
            "class Base {}\n"
            "class App extends Base { public function run(): void { "
            "$this->go(); } public function go(): void {} }\n"
        ),
        ("Base", "App", "App.run", "App.go"),
        True,
        ((EdgeKind.IMPORTS, "Foo\\Bar"), (EdgeKind.INHERITS, "Base"), (EdgeKind.CALLS, "App.go")),
    ),
    "apex": LanguageMatrixCase(
        "public class App extends Base { public void run() { helper(); } }\n",
        ("App", "App.run"),
        True,
        ((EdgeKind.INHERITS, "Base"), (EdgeKind.CALLS, "helper")),
    ),
    "php": LanguageMatrixCase(
        (
            "<?php\n"
            "use Foo\\Bar;\n"
            "interface IRun {}\n"
            "class Base {}\n"
            "class App extends Base implements IRun { public function run() { $this->go(); } }\n"
        ),
        ("IRun", "Base", "App", "App.run"),
        True,
        (
            (EdgeKind.IMPORTS, "Foo\\Bar"),
            (EdgeKind.INHERITS, "Base"),
            (EdgeKind.IMPLEMENTS, "IRun"),
            (EdgeKind.CALLS, "App.go"),
        ),
    ),
    "powershell": LanguageMatrixCase(
        (
            "class Base {}\n"
            "class App : Base { [int] Run([int]$x) { return $x } }\n"
            "function Invoke-Task($x) { return $x }\n"
        ),
        ("Base", "App", "App.Run", "Invoke-Task"),
        True,
    ),
    "squirrel": LanguageMatrixCase(
        "class Base {}\nclass App extends Base { function run(x) { return helper(x); } }\n",
        ("Base", "App", "App.run"),
        True,
        ((EdgeKind.CALLS, "helper"),),
    ),
    # Grammar family profile: go_package.
    "go": LanguageMatrixCase(
        'package main\nimport "fmt"\ntype App struct{}\nfunc (a App) Run() { fmt.Println("hi") }\n',
        ("App", "App.Run"),
        True,
        ((EdgeKind.IMPORTS, "fmt"), (EdgeKind.CALLS, "fmt.Println")),
    ),
    "gomod": LanguageMatrixCase(
        "module example.com/app\ngo 1.22\nrequire github.com/pkg/errors v0.9.1\n",
        (),
        False,
        ((EdgeKind.IMPORTS, "github.com/pkg/errors"),),
    ),
}
