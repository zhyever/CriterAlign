#include <iostream>
#include <vector>

using namespace std;

// Function to calculate the next state of a cell based on Rule 30
bool rule30(bool left, bool center, bool right) {
    if (left && center && right) return false;
    if (left && center && !right) return false;
    if (left && !center && right) return true;
    if (left && !center && !right) return true;
    if (!left && center && right) return true;
    if (!left && center && !right) return false;
    if (!left && !center && right) return false;
    if (!left && !center && !right) return false;
    return false; // Should never reach here, but good to have a default
}

int main() {
    int num_generations = 40;
    int num_cells = 81; // Make it odd so there's a clear center

    // Initialize the first generation
    vector<bool> cells(num_cells, false);
    cells[num_cells / 2] = true; // Start with a single alive cell in the middle

    // Add padding
    cout << endl << "Rule 30 Cellular Automaton:" << endl << endl;

    // Generate and print each generation
    for (int i = 0; i < num_generations; ++i) {
        // Print the current generation
        for (bool cell : cells) {
            cout << (cell ? '#' : ' '); // Using '#' for alive, ' ' for dead
        }
        cout << endl;

        // Calculate the next generation
        vector<bool> next_generation(num_cells);
        for (int j = 0; j < num_cells; ++j) {
            // Get the states of the left, center, and right neighbors
            bool left = (j > 0) ? cells[j - 1] : false; // Treat edges as dead
            bool center = cells[j];
            bool right = (j < num_cells - 1) ? cells[j + 1] : false; // Treat edges as dead

            // Apply Rule 30
            next_generation[j] = rule30(left, center, right);
        }

        // Update the current generation
        cells = next_generation;
    }

    cout << endl; // Add padding at the end

    return 0;
}