#include <iostream>
#include <vector>
#include <string>
using namespace std;

// Color definitions for ANSI escape codes
// Make sure your terminal supports them
const string RESET = "\x1b[0m";
const string BRIGHT_BLACK = "\x1b[90m";
const string BRIGHT_GREEN = "\x1b[92m";

// Apply Rule 30 to determine the next cell based on neighbors
int rule30(int left, int center, int right) {
    int neighborhood = (left << 2) | (center << 1) | right;
    switch (neighborhood) {
        // 100 -> 1, 011 -> 1, 010 -> 1, 001 -> 1
        case 4: 
        case 3:
        case 2:
        case 1:
            return 1;
        default:
            return 0;
    }
}

int main() {
    const int width = 61;      // Number of cells
    const int generations = 20; // Number of generations
    
    // Initialize cells: all 0, except middle
    vector<int> currentRow(width, 0);
    currentRow[width / 2] = 1;
    
    // Print the initial row
    cout << "|" << BRIGHT_BLACK;
    for (int cell : currentRow) {
        if (cell == 1) {
            cout << BRIGHT_GREEN << "X" << BRIGHT_BLACK;
        } else {
            cout << ".";
        }
    }
    cout << RESET << "|" << endl;
    
    // Generate subsequent generations
    for (int g = 0; g < generations; g++) {
        vector<int> nextRow(width, 0);
        for (int i = 0; i < width; i++) {
            int left   = currentRow[(i - 1 + width) % width];
            int center = currentRow[i];
            int right  = currentRow[(i + 1) % width];
            nextRow[i] = rule30(left, center, right);
        }
        
        // Print new row
        cout << "|" << BRIGHT_BLACK;
        for (int cell : nextRow) {
            if (cell == 1) {
                cout << BRIGHT_GREEN << "X" << BRIGHT_BLACK;
            } else {
                cout << ".";
            }
        }
        cout << RESET << "|" << endl;
        
        currentRow = nextRow;
    }
    
    return 0;
}