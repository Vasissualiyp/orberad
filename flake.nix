{
  description = "agentctl-core: development shell";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/c555305170f8bdcc9d420912c04cdf3d6d61d08c";

  outputs =
    { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" "x86_64-darwin" "aarch64-darwin" ];
      forAll = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      devShells = forAll (pkgs: {
        default = pkgs.mkShell (
          {
            packages = [
              pkgs.uv
              pkgs.python3
              pkgs.nodejs
              pkgs.tmux
              pkgs.git
              pkgs.jq
              pkgs.openssh
            ] ++ pkgs.lib.optionals pkgs.stdenv.isLinux [ pkgs.util-linux ];
          }
          // pkgs.lib.optionalAttrs pkgs.stdenv.isLinux {
            PLAYWRIGHT_BROWSERS_PATH = "${pkgs.playwright-driver.browsers}";
            PLAYWRIGHT_SKIP_VALIDATE_HOST_REQUIREMENTS = "true";
          }
        );
      });
    };
}
