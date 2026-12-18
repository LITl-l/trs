{
  description = "trs validation project: a room booking service checked with trs the way a user would (ADR 0012)";

  # trs is referenced as a flake input, as a project using it would (ADR 0001).
  inputs.trs.url = "path:..";
  inputs.nixpkgs.follows = "trs/nixpkgs";

  outputs = { self, nixpkgs, trs }:
    let
      forAll = f: nixpkgs.lib.genAttrs [ "x86_64-linux" "aarch64-linux" ] (system: f nixpkgs.legacyPackages.${system});
      tools = pkgs: [ trs.packages.${pkgs.stdenv.hostPlatform.system}.trs
                      trs.packages.${pkgs.stdenv.hostPlatform.system}.universalmutator
                      pkgs.python3 pkgs.bubblewrap pkgs.diffutils ];
    in {
      apps = forAll (pkgs: {
        validate = {
          type = "app";
          program = "${pkgs.writeShellApplication {
            name = "validate";
            runtimeInputs = tools pkgs;
            text = ''exec python3 ${self}/validate.py "$@"'';
          }}/bin/validate";
        };
      });
      devShells = forAll (pkgs: { default = pkgs.mkShell { packages = tools pkgs; }; });
    };
}
