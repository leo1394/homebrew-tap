  uses_from_macos "git"

  def install
    bin.install "gits"
    chmod 0755, bin/"gits"
    generate_completions_from_executable(bin/"gits", "__completion")
    man1.mkpath
    (man1/"gits.1").write Utils.safe_popen_read(bin/"gits", "__manpage")
  end

  test do
    assert_match "gits version #{version} (", shell_output("#{bin}/gits --version")
    assert_path_exists bash_completion/"gits"
    assert_path_exists zsh_completion/"_gits"
    assert_path_exists fish_completion/"gits.fish"
    assert_match "manage Git submodules", (man1/"gits.1").read
    system "git", "init", "project"
    assert_match "disabled", shell_output("cd project && #{bin}/gits list")
  end
end
