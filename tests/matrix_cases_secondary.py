"""Secondary grammar profile matrix fixtures (sexp_lisp through markup_config)."""

from magallan.domain.contracts import EdgeKind, SymbolKind
from tests.matrix_models import LanguageMatrixCase

SECONDARY_MATRIX_CASES: dict[str, LanguageMatrixCase] = {
    # Grammar family profile: sexp_lisp.
    "clojure": LanguageMatrixCase(
        "(ns app.core (:require [clojure.string :as str]))\n(defn add [a b]\n  (helper a b))\n",
        ("app.core", "add"),
        False,
        ((EdgeKind.CALLS, "helper"),),
    ),
    "scheme": LanguageMatrixCase(
        "(define (add a b)\n  (helper a b))\n",
        ("add",),
        False,
        ((EdgeKind.CALLS, "helper"),),
    ),
    "commonlisp": LanguageMatrixCase(
        "(defun add (a b)\n  (helper a b))\n",
        ("add",),
        False,
        ((EdgeKind.CALLS, "helper"),),
    ),
    "racket": LanguageMatrixCase(
        "#lang racket\n(require racket/list)\n(define (add a b)\n  (helper a b))\n",
        ("add",),
        False,
        ((EdgeKind.IMPORTS, "racket/list"), (EdgeKind.CALLS, "helper")),
    ),
    "fennel": LanguageMatrixCase(
        "(local mod (require :mod))\n(fn add [a b]\n  (helper a b))\n",
        ("add",),
        False,
        ((EdgeKind.IMPORTS, ":mod"), (EdgeKind.CALLS, "helper")),
    ),
    "janet": LanguageMatrixCase(
        "(import ./mod)\n(defn add [a b]\n  (helper a b))\n",
        ("add",),
        True,
        ((EdgeKind.IMPORTS, "./mod"), (EdgeKind.CALLS, "helper")),
    ),
    "wat": LanguageMatrixCase(
        "(module\n  (func $add (param $a i32) (result i32)\n    (local.get $a)))\n",
        ("$add",),
        True,
    ),
    # Grammar family profile: query_policy.
    "sql": LanguageMatrixCase(
        (
            "CREATE TABLE users (id INT PRIMARY KEY);\n"
            "CREATE FUNCTION add_nums(a INT) RETURNS INT AS $$ SELECT a; $$ LANGUAGE SQL;\n"
        ),
        ("users", "add_nums"),
        True,
        forbidden_kinds=(SymbolKind.CLASS,),
    ),
    "graphql": LanguageMatrixCase(
        "interface Node { id: ID! }\ntype User implements Node { id: ID! }\nenum Role { ADMIN }\n",
        ("Node", "User", "Role"),
        False,
    ),
    "promql": LanguageMatrixCase(
        'sum(rate(http_requests_total{job="api"}[5m])) by (route)\n',
        (),
        False,
        ((EdgeKind.CALLS, "rate"),),
    ),
    "rego": LanguageMatrixCase(
        "package authz\nimport rego.v1\nallow if {\n  helper(input.user)\n}\n",
        ("authz", "authz.allow"),
        True,
        ((EdgeKind.IMPORTS, "rego.v1"), (EdgeKind.CALLS, "helper")),
    ),
    "sparql": LanguageMatrixCase(
        (
            "PREFIX foaf: <http://xmlns.com/foaf/0.1/>\n"
            "SELECT ?name WHERE { ?person foaf:name ?name }\n"
        ),
        (),
        False,
    ),
    # Grammar family profile: schema_idl.
    "prisma": LanguageMatrixCase(
        "model User {\n  id Int @id\n}\nenum Role {\n  USER\n}\n",
        ("User", "Role"),
        False,
    ),
    "proto": LanguageMatrixCase(
        (
            'syntax = "proto3";\n'
            'import "common.proto";\n'
            "message Req { string id = 1; }\n"
            "service Greeter { rpc Say (Req) returns (Req); }\n"
        ),
        ("Req", "Greeter", "Greeter.Say"),
        False,
        ((EdgeKind.IMPORTS, "common.proto"),),
    ),
    "thrift": LanguageMatrixCase(
        (
            'include "shared.thrift"\n'
            "struct User { 1: i32 id }\n"
            "enum Role { ADMIN = 1 }\n"
            "service Auth { User getUser(1: i32 id) }\n"
        ),
        ("User", "Role", "Auth"),
        False,
        ((EdgeKind.IMPORTS, "shared.thrift"),),
    ),
    "capnp": LanguageMatrixCase(
        (
            "@0xdbb9ad1f14bf0b36;\n"
            'using Import = import "foo.capnp";\n'
            "struct Point { x @0 :Int32; }\n"
            "enum Color { red @0; }\n"
        ),
        ("Point", "Color"),
        False,
        ((EdgeKind.IMPORTS, "foo.capnp"),),
    ),
    "yang": LanguageMatrixCase(
        (
            "module example {\n"
            '  namespace "urn:example";\n'
            "  prefix ex;\n"
            "  import ietf-yang-types { prefix yang; }\n"
            "}\n"
        ),
        ("example",),
        False,
    ),
    "smithy": LanguageMatrixCase(
        (
            '$version: "2"\n'
            "namespace example.weather\n"
            "use aws.api#service\n"
            "structure WeatherInput { city: String }\n"
        ),
        ("example.weather", "WeatherInput"),
        False,
        ((EdgeKind.IMPORTS, "aws.api#service"),),
    ),
    # Grammar family profile: hdl_scientific.
    "verilog": LanguageMatrixCase(
        (
            '`include "defs.vh"\n'
            "module adder(input logic a);\n"
            "  function automatic int inc(input int x); return helper(x); endfunction\n"
            "endmodule\n"
        ),
        ("adder", "adder.inc"),
        False,
        ((EdgeKind.IMPORTS, "defs.vh"), (EdgeKind.CALLS, "helper")),
    ),
    "systemverilog": LanguageMatrixCase(
        (
            '`include "defs.svh"\n'
            "class base; endclass\n"
            "class app extends base; function int run(int x); "
            "return helper(x); endfunction endclass\n"
        ),
        ("base", "app", "app.run"),
        False,
        ((EdgeKind.IMPORTS, "defs.svh"), (EdgeKind.INHERITS, "base"), (EdgeKind.CALLS, "helper")),
    ),
    "vhdl": LanguageMatrixCase(
        (
            "library ieee;\n"
            "use ieee.std_logic_1164.all;\n"
            "entity top is end entity;\n"
            "architecture rtl of top is\n"
            "  function inc(x : integer) return integer is\n"
            "  begin\n"
            "    return helper(x);\n"
            "  end function;\n"
            "begin\n"
            "end architecture;\n"
        ),
        ("top", "rtl", "rtl.inc"),
        False,
        ((EdgeKind.IMPORTS, "ieee.std_logic_1164.all"),),
    ),
    "matlab": LanguageMatrixCase(
        "function y = add(a, b)\n  y = helper(a, b);\nend\n",
        ("add",),
        True,
        ((EdgeKind.CALLS, "helper"),),
    ),
    "fortran": LanguageMatrixCase(
        (
            "module math_mod\n"
            "  use iso_fortran_env\n"
            "contains\n"
            "  function add(a, b) result(res)\n"
            "    integer, intent(in) :: a, b\n"
            "    integer :: res\n"
            "    res = helper(a, b)\n"
            "  end function add\n"
            "end module math_mod\n"
        ),
        ("math_mod", "math_mod.add"),
        False,
        ((EdgeKind.IMPORTS, "iso_fortran_env"), (EdgeKind.CALLS, "helper")),
    ),
    "pascal": LanguageMatrixCase(
        (
            "unit App;\n"
            "interface\n"
            "uses SysUtils;\n"
            "type TApp = class end;\n"
            "function Add(A: Integer): Integer;\n"
            "implementation\n"
            "function Add(A: Integer): Integer;\n"
            "begin\n"
            "  Result := A;\n"
            "end;\n"
            "end.\n"
        ),
        ("App", "App.TApp", "App.Add"),
        False,
        ((EdgeKind.IMPORTS, "SysUtils"),),
    ),
    "ada": LanguageMatrixCase(
        (
            "with Ada.Text_IO;\n"
            "package body App is\n"
            "  function Add(A : Integer) return Integer is\n"
            "  begin\n"
            "    return Helper(A);\n"
            "  end Add;\n"
            "end App;\n"
        ),
        ("App", "App.Add"),
        True,
        ((EdgeKind.IMPORTS, "Ada.Text_IO"), (EdgeKind.CALLS, "Helper")),
    ),
    "llvm": LanguageMatrixCase(
        (
            "declare i32 @helper(i32)\n"
            "define i32 @add(i32 %a) {\n"
            "  %r = call i32 @helper(i32 %a)\n"
            "  ret i32 %r\n"
            "}\n"
        ),
        ("@add",),
        True,
        ((EdgeKind.CALLS, "@helper"),),
    ),
    # Grammar family profile: markup_config.
    "astro": LanguageMatrixCase(
        "---\nimport Header from './Header.astro';\n---\n<Header />\n",
        (),
        False,
    ),
    "svelte": LanguageMatrixCase(
        "<script>\nconst count = 1;\n</script>\n<main />\n",
        (),
        False,
    ),
    "vue": LanguageMatrixCase(
        "<template><div /></template>\n<script>\nexport default {}\n</script>\n",
        (),
        False,
    ),
    "yaml": LanguageMatrixCase(
        "service:\n  name: magallan\n  port: 8080\n",
        ("service", "service.name", "service.port"),
        forbidden_kinds=(SymbolKind.CLASS, SymbolKind.FUNCTION),
    ),
    "toml": LanguageMatrixCase(
        '[service]\nname = "magallan"\n',
        ("service", "service.name"),
        forbidden_kinds=(SymbolKind.CLASS, SymbolKind.FUNCTION),
    ),
    "json": LanguageMatrixCase(
        '{"service": {"name": "magallan"}}',
        ("service", "service.name"),
        forbidden_kinds=(SymbolKind.CLASS, SymbolKind.FUNCTION),
    ),
    "json5": LanguageMatrixCase("{service: {name: 'magallan'}}\n"),
    "jsonc": LanguageMatrixCase('{\n  // comment\n  "name": "magallan"\n}\n'),
    "hcl": LanguageMatrixCase(
        'resource "aws_s3_bucket" "app" {\n  bucket = "my-app"\n}\n', ("resource",)
    ),
    "bicep": LanguageMatrixCase(
        (
            "param envName string = 'prod'\n"
            "resource stg 'Microsoft.Storage/storageAccounts@2021-04-01' = {\n"
            "  name: envName\n"
            "}\n"
        ),
        ("stg",),
    ),
    "nix": LanguageMatrixCase("{ pkgs ? import <nixpkgs> {} }:\n{ name = pkgs; }\n"),
    "cue": LanguageMatrixCase(
        'package app\nimport "strings"\nConfig: { name: strings.ToUpper("a") }\n',
        (),
        False,
        ((EdgeKind.IMPORTS, "strings"),),
    ),
    "kdl": LanguageMatrixCase('server {\n  host "localhost"\n}\n'),
    "ini": LanguageMatrixCase("[server]\nhost = localhost\n", ("server",)),
    "xml": LanguageMatrixCase('<config><server port="8080" /></config>\n'),
    "html": LanguageMatrixCase("<!DOCTYPE html><html><body><h1>Hi</h1></body></html>\n"),
    "css": LanguageMatrixCase(
        '@import "base.css";\n.btn { color: red; }\n',
        (".btn",),
        forbidden_kinds=(SymbolKind.FUNCTION, SymbolKind.CLASS),
    ),
    "scss": LanguageMatrixCase('@import "vars";\n@mixin box($p) { padding: $p; }\n', ("box",)),
    "markdown": LanguageMatrixCase(
        "# Magallan\n\n## Architecture\n\nAST engine.\n",
        ("Magallan", "Architecture"),
        forbidden_kinds=(SymbolKind.FUNCTION, SymbolKind.CLASS),
    ),
    "rst": LanguageMatrixCase("Title\n=====\n\nSection\n-------\n\nBody.\n"),
    "latex": LanguageMatrixCase(
        "\\documentclass{article}\n\\usepackage{amsmath}\n\\section{Intro}\nHello.\n"
    ),
    "dot": LanguageMatrixCase("digraph G {\n  a -> b;\n}\n"),
    "mermaid": LanguageMatrixCase("flowchart TD\n  A[Start] --> B[End]\n"),
    "puppet": LanguageMatrixCase(
        "include stdlib\nclass app {\n  notify { 'hi': }\n}\n",
        ("app",),
        False,
        ((EdgeKind.IMPORTS, "stdlib"),),
    ),
    "twig": LanguageMatrixCase(
        '{% extends "base.html" %}\n{% block content %}Hello{% endblock %}\n'
    ),
    "pug": LanguageMatrixCase("doctype html\nhtml\n  body\n    h1 Hello\n"),
}
