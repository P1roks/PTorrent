{pkgs ? import <nixpkgs> {} }:
pkgs.mkShell {
  buildInputs =
  [
      pkgs.python312
      pkgs.python312Packages.ruff
      pkgs.python312Packages.pytest
      pkgs.python312Packages.rich
      pkgs.python312Packages.construct
      pkgs.python312Packages.construct-typing
      pkgs.uv
  ];
  NIX_PATH = "nixpkgs=" + pkgs.path;
}
