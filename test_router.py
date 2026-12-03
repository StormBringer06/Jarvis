"""Compatibility entry point for the supported context-selection evaluation."""
def main():
    from evaluations.context_selection import main as evaluate
    evaluate()

if __name__ == "__main__":
    main()
