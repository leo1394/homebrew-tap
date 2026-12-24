  def install
    bin.install Dir["*"].fetch(0) => name
    chmod 0755, bin/name
  end

  test do
    assert_match version.to_s, shell_output("#{bin}/#{name} --version")
  end
end
