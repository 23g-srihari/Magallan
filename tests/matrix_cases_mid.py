"""Mid-tier grammar profile matrix fixtures (systems_trait through ml_algebraic)."""

from codepack.domain.contracts import EdgeKind
from tests.matrix_models import LanguageMatrixCase

MID_MATRIX_CASES: dict[str, LanguageMatrixCase] = {
    # Grammar family profile: systems_trait.
    "rust": LanguageMatrixCase(
        (
            "use std::io;\n"
            "pub trait Runner { fn run(&self); }\n"
            "pub struct App;\n"
            "impl Runner for App { fn run(&self) { helper(); } }\n"
        ),
        ("Runner", "App", "App.run"),
        True,
        (
            (EdgeKind.IMPORTS, "std::io"),
            (EdgeKind.IMPLEMENTS, "Runner"),
            (EdgeKind.CALLS, "helper"),
        ),
        forbidden_symbols=("App#2",),
    ),
    "zig": LanguageMatrixCase(
        (
            'const std = @import("std");\n'
            "const Point = struct { x: i32 };\n"
            "pub fn add(a: i32) i32 { return helper(a); }\n"
        ),
        ("Point", "add"),
        True,
        ((EdgeKind.IMPORTS, "std"), (EdgeKind.CALLS, "helper")),
    ),
    "solidity": LanguageMatrixCase(
        (
            'import "./Base.sol";\n'
            "contract Base {}\n"
            "contract App is Base { function run() public { helper(); } }\n"
        ),
        ("Base", "App", "App.run"),
        True,
        ((EdgeKind.IMPORTS, "./Base.sol"), (EdgeKind.INHERITS, "Base"), (EdgeKind.CALLS, "helper")),
    ),
    "cairo": LanguageMatrixCase(
        (
            "use core::option::OptionTrait;\n"
            "struct Point { x: u32 }\n"
            "fn add(a: u32) -> u32 { helper(a) }\n"
        ),
        ("Point", "add"),
        True,
        ((EdgeKind.IMPORTS, "core::option::OptionTrait"), (EdgeKind.CALLS, "helper")),
    ),
    "odin": LanguageMatrixCase(
        (
            "package main\n"
            'import "core:fmt"\n'
            "Point :: struct { x: int }\n"
            "add :: proc(a: int) -> int { return helper(a) }\n"
        ),
        ("Point", "add"),
        True,
        ((EdgeKind.IMPORTS, "core:fmt"), (EdgeKind.CALLS, "helper")),
    ),
    "gleam": LanguageMatrixCase(
        (
            "import gleam/io\n"
            "pub type Point { Point(x: Int) }\n"
            "pub fn add(a: Int) -> Int { helper(a) }\n"
        ),
        ("Point", "add"),
        True,
        ((EdgeKind.IMPORTS, "gleam/io"), (EdgeKind.CALLS, "helper")),
    ),
    "v": LanguageMatrixCase(
        "module main\nimport os\nstruct Point { x int }\nfn add(a int) int { return helper(a) }\n",
        ("Point", "add"),
        True,
        ((EdgeKind.IMPORTS, "os"), (EdgeKind.CALLS, "helper")),
    ),
    "hare": LanguageMatrixCase(
        "use fmt;\nfn add(a: int) int = { return helper(a); };\n",
        ("add",),
        True,
        ((EdgeKind.IMPORTS, "fmt"), (EdgeKind.CALLS, "helper")),
    ),
    "pony": LanguageMatrixCase(
        'use "collections"\nclass App\n  fun add(a: U32): U32 => helper(a)\n',
        ("App", "App.add"),
        True,
        ((EdgeKind.IMPORTS, "collections"), (EdgeKind.CALLS, "helper")),
    ),
    "wgsl": LanguageMatrixCase(
        (
            "struct Light { pos: vec3<f32> };\n"
            "fn add(a: f32, b: f32) -> f32 { return helper(a, b); }\n"
        ),
        ("Light", "add"),
        True,
        ((EdgeKind.CALLS, "helper"),),
    ),
    "swift": LanguageMatrixCase(
        (
            "import Foundation\n"
            "protocol IRun { func run() }\n"
            "class Base {}\n"
            "class App: Base, IRun { func run() { helper() } }\n"
        ),
        ("IRun", "Base", "App", "App.run"),
        True,
        ((EdgeKind.IMPORTS, "Foundation"), (EdgeKind.INHERITS, "Base"), (EdgeKind.CALLS, "helper")),
    ),
    # Grammar family profile: dynamic_script.
    "ruby": LanguageMatrixCase(
        (
            "require 'json'\n"
            "class Base\n"
            "end\n"
            "class App < Base\n"
            "  def run(x)\n"
            "    helper(x)\n"
            "  end\n"
            "end\n"
        ),
        ("Base", "App", "App.run"),
        True,
        ((EdgeKind.IMPORTS, "json"), (EdgeKind.INHERITS, "Base"), (EdgeKind.CALLS, "helper")),
    ),
    "perl": LanguageMatrixCase(
        "use strict;\npackage App;\nsub greet { my ($x) = @_; return helper($x); }\n1;\n",
        ("App", "greet"),
        True,
        ((EdgeKind.IMPORTS, "strict"), (EdgeKind.CALLS, "helper")),
    ),
    "lua": LanguageMatrixCase(
        "local json = require('json')\nlocal function add(a, b)\n  return helper(a)\nend\n",
        ("add",),
        True,
        ((EdgeKind.IMPORTS, "json"), (EdgeKind.CALLS, "helper")),
    ),
    "luau": LanguageMatrixCase(
        "local function add(a: number, b: number): number\n  return helper(a)\nend\n",
        ("add",),
        True,
        ((EdgeKind.CALLS, "helper"),),
    ),
    "r": LanguageMatrixCase(
        "library(stats)\nadd <- function(a, b) {\n  return(helper(a, b))\n}\n",
        (),
        True,
        ((EdgeKind.IMPORTS, "stats"), (EdgeKind.CALLS, "helper")),
    ),
    "julia": LanguageMatrixCase(
        (
            "using LinearAlgebra\n"
            "struct Point\n"
            "  x::Float64\n"
            "end\n"
            "function add(a, b)\n"
            "  return helper(a, b)\n"
            "end\n"
        ),
        ("Point", "add"),
        True,
        ((EdgeKind.IMPORTS, "LinearAlgebra"), (EdgeKind.CALLS, "helper")),
    ),
    "tcl": LanguageMatrixCase(
        "package require json\nproc greet {name} {\n  return $name\n}\n",
        ("greet",),
        True,
    ),
    # Grammar family profile: shell_build.
    "bash": LanguageMatrixCase(
        'source ./env.sh\ngreet() {\n  echo "$1"\n}\ngreet hi\n',
        ("greet",),
        True,
        ((EdgeKind.IMPORTS, "./env.sh"), (EdgeKind.CALLS, "greet")),
    ),
    "fish": LanguageMatrixCase(
        "source ./env.fish\nfunction greet\n  echo $argv[1]\nend\ngreet hi\n",
        ("greet",),
        False,
        ((EdgeKind.IMPORTS, "./env.fish"), (EdgeKind.CALLS, "greet")),
    ),
    "awk": LanguageMatrixCase(
        "function add(a, b) { return helper(a, b) }\n{ total = add($1, $2) }\n",
        ("add",),
        True,
        ((EdgeKind.CALLS, "helper"),),
    ),
    "make": LanguageMatrixCase(
        "include common.mk\nbuild:\n\techo building\n",
        (),
        False,
        ((EdgeKind.IMPORTS, "common.mk"),),
    ),
    "cmake": LanguageMatrixCase(
        (
            "include(GNUInstallDirs)\n"
            "function(my_fn arg)\n"
            '  message(STATUS "${arg}")\n'
            "endfunction()\n"
            "my_fn(hello)\n"
        ),
        (),
        True,
        ((EdgeKind.CALLS, "message"),),
    ),
    "just": LanguageMatrixCase(
        "build target:\n    echo {{target}}\n",
        (),
        True,
    ),
    "ninja": LanguageMatrixCase(
        "include rules.ninja\nrule cc\n  command = gcc -c $in -o $out\nbuild out.o: cc in.c\n",
        ("cc",),
        True,
        ((EdgeKind.IMPORTS, "rules.ninja"),),
    ),
    "meson": LanguageMatrixCase(
        "project('app', 'c')\nsubdir('src')\n",
        (),
        False,
        ((EdgeKind.CALLS, "project"), (EdgeKind.CALLS, "subdir")),
    ),
    "dockerfile": LanguageMatrixCase(
        'FROM python:3.14-slim\nRUN pip install codepack\nCMD ["codepack"]\n',
        (),
        False,
        ((EdgeKind.IMPORTS, "python:3.14-slim"),),
    ),
    # Grammar family profile: ml_algebraic.
    "haskell": LanguageMatrixCase(
        (
            "module Main where\n"
            "import Data.List (sort)\n"
            "data Point = Point Int Int\n"
            "add :: Int -> Int -> Int\n"
            "add a b = helper a b\n"
        ),
        ("Point", "add"),
        True,
        forbidden_symbols=("Int", "Int.Int", "add.Int", "add.Int.Int"),
    ),
    "ocaml": LanguageMatrixCase(
        "open Printf\nmodule Inner = struct\n  let add a b = helper a b\nend\n",
        ("Inner", "Inner.add"),
        True,
        ((EdgeKind.IMPORTS, "Printf"), (EdgeKind.CALLS, "helper")),
        forbidden_symbols=("Inner.add.add",),
    ),
    "elm": LanguageMatrixCase(
        (
            "module Main exposing (main)\n"
            "import Html exposing (text)\n"
            "type alias Model = { count : Int }\n"
            "add : Int -> Int -> Int\n"
            "add a b = helper a b\n"
        ),
        ("Main", "Model"),
        True,
    ),
    "fsharp": LanguageMatrixCase(
        "module App\nopen System\ntype Base() = class end\nlet add a b = helper a b\n",
        ("App", "App.Base", "App.add"),
        True,
        ((EdgeKind.IMPORTS, "System"), (EdgeKind.CALLS, "helper")),
    ),
    "elixir": LanguageMatrixCase(
        "defmodule App do\n  import Enum\n  def run(x) do\n    helper(x)\n  end\nend\n",
        ("App", "App.run"),
        True,
        ((EdgeKind.IMPORTS, "Enum"), (EdgeKind.CALLS, "helper")),
    ),
    "erlang": LanguageMatrixCase(
        "-module(app).\nadd(A, B) -> helper(A, B).\n",
        ("app", "add"),
        True,
        ((EdgeKind.CALLS, "helper"),),
    ),
    "purescript": LanguageMatrixCase(
        (
            "module Main where\n"
            "import Prelude\n"
            "data Point = Point Int Int\n"
            "add :: Int -> Int -> Int\n"
            "add a b = helper a b\n"
        ),
        ("Point", "add"),
        False,
        ((EdgeKind.IMPORTS, "Prelude"),),
        forbidden_symbols=("Int", "add.Int", "add.Int.Int"),
    ),
}
