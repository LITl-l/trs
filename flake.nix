{
  description = "trs: design and conformance checks for human-owned behaviour specs written in Quint";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" "x86_64-darwin" "aarch64-darwin" ];
      forAll = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      packages = forAll (pkgs: rec {
        trs = pkgs.python3Packages.buildPythonApplication {
          pname = "trs";
          version = "0.1.0";
          pyproject = true;
          # Only what the build needs: keeps .jj/, result links and plans out of the store.
          src = pkgs.lib.fileset.toSource {
            root = ./.;
            fileset = pkgs.lib.fileset.unions [ ./LICENSE ./pyproject.toml ./src ./tests ];
          };
          build-system = [ pkgs.python3Packages.setuptools ];
          makeWrapperArgs = [ "--prefix" "PATH" ":" (pkgs.lib.makeBinPath ([ pkgs.quint ] ++ pkgs.lib.optionals pkgs.stdenv.hostPlatform.isLinux [ pkgs.bubblewrap ])) ];
          nativeCheckInputs = [ pkgs.python3Packages.pytestCheckHook ];
          # Integration tests start quint/Apalache; they run in the devShell and CI, not in the sandbox.
          pytestFlags = [ "-m" "not quint" ];
          meta.license = pkgs.lib.licenses.mit;
        };
        universalmutator = pkgs.python3Packages.buildPythonApplication rec {
          pname = "universalmutator";
          version = "1.14.1";
          format = "wheel";
          src = pkgs.fetchPypi {
            inherit pname version;
            format = "wheel";
            dist = "py3";
            python = "py3";
            hash = "sha256-wrs5/RQ8ItkF3T+MXRUTCPW3cmiHobNCn4lLDh6/OwE=";
          };
          dependencies = with pkgs.python3Packages; [ levenshtein tabulate ];
          # comby is imported only for --comby, which the CI template does not use; it is not in nixpkgs.
          pythonRemoveDeps = [ "comby" "python-levenshtein" ];  # levenshtein below provides the same module
          meta = { license = pkgs.lib.licenses.asl20; mainProgram = "mutate"; };
        };
        default = trs;
      });

      devShells = forAll (pkgs: {
        default = pkgs.mkShell {
          packages = [ (pkgs.python3.withPackages (ps: [ ps.pytest ])) pkgs.quint ]
            ++ pkgs.lib.optionals pkgs.stdenv.hostPlatform.isLinux [ pkgs.bubblewrap ];
        };
        mutation = pkgs.mkShell {
          packages = [ self.packages.${pkgs.stdenv.hostPlatform.system}.trs
                       self.packages.${pkgs.stdenv.hostPlatform.system}.universalmutator
                       pkgs.python3 ];
        };
      });

      checks = forAll (pkgs: {
        trs = self.packages.${pkgs.stdenv.hostPlatform.system}.trs;
        universalmutator = self.packages.${pkgs.stdenv.hostPlatform.system}.universalmutator;
      });
    };
}
