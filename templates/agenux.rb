  on_macos do
    depends_on macos: :sequoia
    depends_on arch: :arm64
  end

  def install
    root = [buildpath, buildpath/version.to_s, buildpath/"agenux"/version.to_s].find { |p| (p/"bin/agenux").file? }
    odie "Missing Agenux binary" unless root
    %w[agenux agenux-exec agenux-install agenux-state-check].each do |name|
      bin.install root/"bin"/name
    end
    (libexec/"agenux").install root/"libexec/agenux/bridge.ts", root/"libexec/agenux/requirements.txt"
    docs = OS.mac? ? root/"share/doc/agenux" : root
    doc.install docs/"LICENSE", docs/"NOTICE"
  end

  def caveats
    "Update this installation with brew upgrade leo1394/tap/agenux."
  end

  test do
    output = shell_output("#{bin}/agenux --version")
    assert_match "agenux version #{version} (", output
    assert_equal output, shell_output("#{bin}/agenux version")
    assert_match "piEntryPresent", shell_output("#{bin}/agenux doctor")
    assert_path_exists libexec/"agenux/requirements.txt"
    assert_path_exists libexec/"agenux/bridge.ts"
    assert_predicate bin/"agenux-install", :executable?
  end
end
